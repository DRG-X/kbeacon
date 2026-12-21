"""Diagnose ROS build dependencies and callback hazards without running source."""

import ast
import re
import xml.etree.ElementTree as ET
from bisect import bisect_right
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Literal
from xml.parsers import expat

from tree_sitter import Language, Parser
from tree_sitter_cpp import language as cpp_language

from ._concurrency_cpp import check_cpp
from ._concurrency_py import check_python
from ._concurrency_types import ConcurrencyCode
from ._launch_executables import (
    LaunchExecutableIndex,
    MissingLaunchExecutable,
    MissingLaunchParameter,
)
from ._parameters import ParameterFinding, ParameterIndex, check_launch_parameter_scope
from ._paths import read_workspace_file
from ._source_dependencies import (
    SourceDependency,
    SourceDependencyIndex,
    cpp_dependencies,
    python_dependencies,
)
from ._unused_dependencies import candidate_dependencies, unreferenced
from .codegraph import MAX_SOURCE_BYTES
from .launch_graph import parameter_file_targets
from .scanner import (
    MAX_MANIFEST_BYTES,
    WorkspacePackage,
    WorkspaceScan,
    _manifest_anchors,
    _parse_manifest,
)

_MAX_CMAKE_BYTES = 512 * 1024
_BUILTIN_ROS_PACKAGES = frozenset(
    {
        "action_msgs",
        "ament_cmake",
        "ament_cmake_auto",
        "builtin_interfaces",
        "diagnostic_msgs",
        "geometry_msgs",
        "lifecycle_msgs",
        "nav_msgs",
        "rclcpp",
        "rclcpp_action",
        "rclcpp_components",
        "rclcpp_lifecycle",
        "rosgraph_msgs",
        "rosidl_cmake",
        "rosidl_default_generators",
        "rosidl_default_runtime",
        "sensor_msgs",
        "std_msgs",
        "std_srvs",
        "tf2",
        "tf2_geometry_msgs",
        "tf2_ros",
        "trajectory_msgs",
        "visualization_msgs",
    }
)
_BUILD_TAGS = frozenset({"depend", "build_depend", "buildtool_depend"})
_BUILD_TOOLS = frozenset(
    {"ament_cmake", "ament_cmake_auto", "rosidl_default_generators"}
)
_RUNTIME_TAGS = frozenset({"depend", "exec_depend", "run_depend"})
_SHARE_RESOURCES = {
    "launch": "launch",
    "config": "parameter_yaml_candidate",
    "urdf": "urdf",
}
_INSTALL_OPTIONS = frozenset(
    {
        "TYPE",
        "DESTINATION",
        "PERMISSIONS",
        "FILE_PERMISSIONS",
        "DIRECTORY_PERMISSIONS",
        "CONFIGURATIONS",
        "COMPONENT",
        "RENAME",
        "OPTIONAL",
        "EXCLUDE_FROM_ALL",
        "USE_SOURCE_PERMISSIONS",
        "FILES_MATCHING",
        "PATTERN",
        "REGEX",
    }
)
_CONTROL_ENDS = {
    "block": "endblock",
    "foreach": "endforeach",
    "function": "endfunction",
    "if": "endif",
    "macro": "endmacro",
    "while": "endwhile",
}
_COMMAND_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_TOKEN = re.compile(
    r"(?P<bracket>\#?\[(?P<level>=*)\[)|(?P<comment>\#[^\n]*)|"
    r'(?P<quote>"(?:[^"\\]|\\[\s\S])*")|(?P<paren>[()])|'
    r'(?P<word>(?:\\[\s\S]|[^\s()"#\\])+)|(?P<space>\s+)'
)


@dataclass(frozen=True)
class WorkspaceDiagnostic:
    code: (
        Literal[
            "DEP-001",
            "DEP-002",
            "DEP-003",
            "DEP-004",
            "DEP-005",
            "DEP-006",
            "DEP-007",
            "DEP-008",
            "DEP-009",
            "DEP-010",
            "DEP-011",
            "DEP-012",
        ]
        | ConcurrencyCode
    )
    detail: str
    path: str
    line: int
    col: int
    manifest_path: str
    repair: tuple[tuple[str, str], ...] = ()
    severity: Literal["error", "warning", "info"] = "error"


@dataclass(frozen=True)
class WorkspaceDiagnosticIssue:
    path: str
    code: Literal[
        "read_error",
        "unsupported_cmake",
        "unsupported_python",
        "unsupported_cpp",
        "migration_read_error",
        "rosdep_unavailable",
    ]
    detail: str


@dataclass(frozen=True)
class WorkspaceDiagnostics:
    diagnostics: tuple[WorkspaceDiagnostic, ...]
    issues: tuple[WorkspaceDiagnosticIssue, ...]


@dataclass(frozen=True)
class _Command:
    name: str
    args: tuple[str, ...]
    line: int
    col: int
    scoped: bool
    has_bracket_arguments: bool


def _tokens(source: str) -> Iterator[tuple[str, str, int]]:
    offset = 0
    while offset < len(source):
        match = _TOKEN.match(source, offset)
        if not match:
            raise ValueError("Unsupported or unterminated CMake token")
        start, offset = offset, match.end()
        kind, value = match.lastgroup, match[0]
        if kind == "bracket":
            close = f"]{match['level']}]"
            end = source.find(close, offset)
            if end == -1:
                raise ValueError("Unterminated CMake bracket argument or comment")
            if not value.startswith("#"):
                yield "argument", source[offset:end], start
            offset = end + len(close)
        elif kind in {"word", "paren", "quote"}:
            yield kind, value[1:-1] if kind == "quote" else value, start


def _commands(source: str) -> Iterator[_Command]:
    line_starts = [0, *(match.end() for match in re.finditer("\n", source))]
    tokens = iter(_tokens(source))
    scopes: list[str] = []
    for kind, name, offset in tokens:
        opening = next(tokens, None)
        if (
            kind != "word"
            or not _COMMAND_NAME.fullmatch(name)
            or (not opening or opening[:2] != ("paren", "("))
        ):
            raise ValueError("Unsupported CMake command syntax")
        args: list[str] = []
        depth = 1
        has_bracket_arguments = False
        for arg_kind, value, _ in tokens:
            if arg_kind == "paren":
                depth += 1 if value == "(" else -1
                if depth == 0:
                    break
            has_bracket_arguments |= arg_kind == "argument"
            args.append(value)
        else:
            raise ValueError("Unterminated CMake command")

        name = name.lower()
        if name in _CONTROL_ENDS:
            scopes.append(_CONTROL_ENDS[name])
        elif scopes and name == scopes[-1]:
            scopes.pop()
        else:
            line = bisect_right(line_starts, offset)
            yield _Command(
                name,
                tuple(args),
                line,
                offset - line_starts[line - 1] + 1,
                bool(scopes),
                has_bracket_arguments,
            )
            if name == "return" and not scopes:
                return
    if scopes:
        raise ValueError("Unterminated CMake control block")


def _project_diagnostics(
    package: WorkspacePackage,
    cmake_path: str,
    commands: tuple[_Command, ...],
    known_packages: frozenset[str],
) -> Iterator[WorkspaceDiagnostic]:
    declared = {dependency.name for dependency in package.dependencies}
    provided = {
        command.args[0].lower()
        for command in commands
        if command.name == "fetchcontent_declare" and command.args
    }
    found = {
        command.args[0]
        for command in commands
        if command.name == "find_package" and command.args
    }
    reported: set[str] = set()
    for command in commands:
        if command.name == "find_package" and command.args:
            target = command.args[0]
            if (
                target in known_packages
                and target != package.name
                and target not in declared
                and target not in reported
                and target.lower() not in provided
            ):
                reported.add(target)
                yield WorkspaceDiagnostic(
                    "DEP-004",
                    f"find_package({target}) has no matching dependency in package.xml.",
                    cmake_path,
                    command.line,
                    command.col,
                    package.manifest_path,
                    (
                        (
                            "buildtool_depend"
                            if target in _BUILD_TOOLS
                            else "build_depend",
                            target,
                        ),
                    ),
                )

    for command in commands:
        if (
            command.name != "rosidl_generate_interfaces"
            or "SKIP_INSTALL" in command.args
        ):
            continue
        missing: list[str] = []
        repair: list[tuple[str, str]] = []
        if "rosidl_default_generators" in found:
            if not any(
                item.name == "rosidl_default_generators" and item.tag in _BUILD_TAGS
                for item in package.dependencies
            ):
                missing.append("rosidl_default_generators build dependency")
                repair.append(("buildtool_depend", "rosidl_default_generators"))
            if not any(
                item.name == "rosidl_default_runtime" and item.tag in _RUNTIME_TAGS
                for item in package.dependencies
            ):
                missing.append("rosidl_default_runtime runtime dependency")
                repair.append(("exec_depend", "rosidl_default_runtime"))
        if "SKIP_GROUP_MEMBERSHIP_CHECK" not in command.args and not any(
            item.name == "rosidl_interface_packages"
            for item in package.group_memberships
        ):
            missing.append("rosidl_interface_packages group membership")
            repair.append(("member_of_group", "rosidl_interface_packages"))
        if missing:
            yield WorkspaceDiagnostic(
                "DEP-006",
                "Installed interfaces require manifest declarations for "
                + ", ".join(missing)
                + ".",
                cmake_path,
                command.line,
                command.col,
                package.manifest_path,
                tuple(repair) if package.format >= 3 else (),
            )
            return


def _source_diagnostics(
    package: WorkspacePackage,
    path: str,
    references: Iterable[SourceDependency],
    local_dependencies: tuple[str, ...],
    local_package_names: set[str],
    installed_launch: bool,
) -> Iterator[WorkspaceDiagnostic]:
    declarations: dict[str, set[str]] = {}
    for dependency in package.dependencies:
        declarations.setdefault(dependency.name, set()).add(dependency.tag)
    seen = {package.name}
    for reference in references:
        target = reference.package
        if target in seen:
            continue
        seen.add(target)
        tags = declarations.get(target)
        if tags is None:
            if target in local_dependencies or (
                package.group_dependencies and target not in local_package_names
            ):
                continue
            yield WorkspaceDiagnostic(
                "DEP-001",
                f"Source reference {reference.reference!r} uses ROS package {target}, "
                "which has no dependency declaration in package.xml.",
                path,
                reference.line,
                reference.col,
                package.manifest_path,
            )
        elif installed_launch and tags.isdisjoint(_RUNTIME_TAGS):
            yield WorkspaceDiagnostic(
                "DEP-003",
                f"The launch install rule includes this file, which imports {target}. "
                f"package.xml declares only {', '.join(sorted(tags))}. "
                "Review its runtime dependency declaration.",
                path,
                reference.line,
                reference.col,
                package.manifest_path,
                severity="warning",
            )


def _resource_diagnostics(
    package: WorkspacePackage,
    cmake_path: str,
    commands: tuple[_Command, ...],
    resources: set[PurePosixPath],
) -> Iterator[WorkspaceDiagnostic]:
    if not resources:
        return
    package_calls = {"ament_package", "ament_auto_package"}
    anchor = next(
        (item for item in commands if not item.scoped and item.name in package_calls),
        None,
    )
    # Included files and hooks may contain install declarations outside this input.
    if anchor is None or any(
        item.name in {"include", "add_subdirectory", "cmake_language"}
        or (item.name in package_calls and "CONFIG_EXTRAS" in item.args)
        for item in commands
    ):
        return
    directories: set[PurePosixPath] = set()
    files: set[PurePosixPath] = set()
    for item in commands:
        if item.name == "ament_auto_package" and "INSTALL_TO_SHARE" in item.args:
            paths = item.args[item.args.index("INSTALL_TO_SHARE") + 1 :]
            covered = directories
        elif item.name == "install" and item.args:
            kind = item.args[0]
            if kind in {"SCRIPT", "CODE"}:
                return
            if kind not in {"DIRECTORY", "FILES", "PROGRAMS"}:
                continue
            stop = next(
                (
                    index
                    for index, arg in enumerate(item.args)
                    if arg in _INSTALL_OPTIONS
                ),
                len(item.args),
            )
            paths = item.args[1:stop]
            covered = directories if kind == "DIRECTORY" else files
        else:
            continue
        for path in paths:
            literal = path.removeprefix("${CMAKE_CURRENT_SOURCE_DIR}/").removeprefix(
                "${PROJECT_SOURCE_DIR}/"
            )
            relative = PurePosixPath(literal)
            if (
                "$" in literal
                or ";" in literal
                or "\\" in literal
                or relative.is_absolute()
                or ".." in relative.parts
            ):
                return
            covered.add(relative)

    missing = {path.parts[0] for path in resources}
    for resource in resources:
        if resource in files or any(
            resource.is_relative_to(item) for item in directories
        ):
            missing.discard(resource.parts[0])
    for folder in sorted(missing):
        yield WorkspaceDiagnostic(
            "DEP-009",
            f"The {folder}/ directory contains ROS resources with no visible CMake install rule.",
            cmake_path,
            anchor.line,
            anchor.col,
            package.manifest_path,
            severity="warning",
        )


def _launch_executable_diagnostics(
    package: WorkspacePackage, path: str, findings: Iterable[MissingLaunchExecutable]
) -> Iterator[WorkspaceDiagnostic]:
    for item in findings:
        detail = (
            f"Launch executable {item.executable!r} is missing from the explicit "
            f"console_scripts list for {item.package!r} in {item.metadata_path}."
            if item.build_type == "ament_python"
            else f"Launch executable {item.executable!r} has no explicit install to "
            f"lib/{item.package} in {item.metadata_path}."
        )
        yield WorkspaceDiagnostic(
            "DEP-007", detail, path, item.line, item.col, package.manifest_path
        )


def diagnose_workspace(workspace: WorkspaceScan) -> WorkspaceDiagnostics:
    """Return source-anchored diagnostics supported by the captured workspace."""
    cmake_paths = {file.path for file in workspace.files if file.kind == "cmake"}
    known_packages = _BUILTIN_ROS_PACKAGES.union(
        package.name for package in workspace.packages
    )
    diagnostics: list[WorkspaceDiagnostic] = []
    issues: list[WorkspaceDiagnosticIssue] = []
    installs_launch: set[str] = set()
    launch_index = LaunchExecutableIndex(workspace)
    parameter_index = ParameterIndex(workspace)
    checked_parameter_targets: set[tuple[str, str, str, str]] = set()
    parameter_scopes: list[ParameterFinding] = []
    resources: dict[str, set[PurePosixPath]] = {}
    cmake_commands: dict[str, tuple[_Command, ...]] = {}
    for file in workspace.files:
        if file.package_path is None:
            continue
        relative = PurePosixPath(file.path).relative_to(file.package_path)
        if (
            len(relative.parts) > 1
            and _SHARE_RESOURCES.get(relative.parts[0]) == file.kind
        ):
            resources.setdefault(file.package_path, set()).add(relative)
    for package in workspace.packages:
        if package.build_type == "ament_python":
            python_install = launch_index.missing_python_resources(
                package, resources.get(package.path, set())
            )
            if python_install is not None:
                anchor, missing = python_install
                setup_path = (PurePosixPath(package.path) / "setup.py").as_posix()
                for folder in sorted({path.parts[0] for path in missing}):
                    example = min(
                        path.as_posix() for path in missing if path.parts[0] == folder
                    )
                    diagnostics.append(
                        WorkspaceDiagnostic(
                            "DEP-009",
                            f"{example} has no visible data_files install to its package share directory.",
                            setup_path,
                            anchor.lineno,
                            anchor.col_offset + 1,
                            package.manifest_path,
                            severity="warning",
                        )
                    )
            continue
        if package.build_type not in {"ament_cmake", "ament_cmake_auto"}:
            continue
        cmake_path = (PurePosixPath(package.path) / "CMakeLists.txt").as_posix()
        if cmake_path not in cmake_paths:
            continue
        try:
            source = read_workspace_file(workspace.root, cmake_path, _MAX_CMAKE_BYTES)
            all_commands = tuple(_commands(source.decode("utf-8-sig")))
        except OSError as error:
            issues.append(
                WorkspaceDiagnosticIssue(
                    cmake_path, "read_error", error.strerror or type(error).__name__
                )
            )
            continue
        except ValueError as error:
            issues.append(
                WorkspaceDiagnosticIssue(cmake_path, "unsupported_cmake", str(error))
            )
            continue
        cmake_commands[package.path] = all_commands
        launch_index.record_cmake(package, all_commands)
        commands = tuple(item for item in all_commands if not item.scoped)
        diagnostics.extend(
            _project_diagnostics(package, cmake_path, commands, known_packages)
        )
        diagnostics.extend(
            _resource_diagnostics(
                package, cmake_path, all_commands, resources.get(package.path, set())
            )
        )
        if any(
            command.name == "install"
            and command.args[:3] == ("DIRECTORY", "launch", "DESTINATION")
            and len(command.args) == 4
            and command.args[3] in {f"share/{package.name}", "share/${PROJECT_NAME}"}
            for command in commands
        ):
            installs_launch.add(package.path)
    packages = {package.path: package for package in workspace.packages}
    package_names = {package.name for package in workspace.packages}
    local_dependencies = workspace.dependencies_by_package
    dependency_index = SourceDependencyIndex(workspace)
    unused = candidate_dependencies(workspace, cmake_commands)
    cpp_parser = Parser(Language(cpp_language()))
    for file in workspace.files:
        if file.package_path is None or file.package_path not in packages:
            continue
        package = packages[file.package_path]
        if file.kind == "launch" and file.path.endswith((".xml", ".yaml", ".yml")):
            diagnostics.extend(
                _launch_executable_diagnostics(
                    package, file.path, launch_index.check_frontend(file.path)
                )
            )
            continue
        launch_file = file.kind == "launch" and file.path.endswith(".py")
        if file.kind not in {"python", "cpp"} and not launch_file:
            continue
        launch_findings: tuple[MissingLaunchExecutable, ...] = ()
        parameter_findings: tuple[MissingLaunchParameter, ...] = ()
        try:
            source = read_workspace_file(workspace.root, file.path, MAX_SOURCE_BYTES)
            decoded = source.decode("utf-8-sig")
            if file.kind != "cpp":
                module = ast.parse(decoded)
                findings = tuple(check_python(module)) if not launch_file else ()
                if launch_file:
                    launch_findings = tuple(launch_index.check(module))
                    parameter_findings = tuple(launch_index.missing_parameters(module))
                    for target in parameter_file_targets(file.path, module):
                        if target in checked_parameter_targets:
                            continue
                        checked_parameter_targets.add(target)
                        launch_package, executable, node, filename = target
                        installed = launch_index.installed_parameter_file(
                            launch_package, executable, filename
                        )
                        if installed is not None:
                            scope = check_launch_parameter_scope(
                                workspace.root, *installed, node
                            )
                            if scope is not None and scope not in parameter_scopes:
                                parameter_scopes.append(scope)
                references = tuple(
                    python_dependencies(module, dependency_index, package.path)
                )
                if file.kind == "python":
                    parameter_index.record(package.path, file.path, module)
            else:
                parsed = cpp_parser.parse(source).root_node
                if parsed.has_error:
                    raise SyntaxError("C++ source could not be parsed")
                findings = tuple(check_cpp(parsed, source))
                references = tuple(
                    cpp_dependencies(
                        parsed, source, dependency_index, file.path, package.path
                    )
                )
        except OSError as error:
            unused.pop(package.path, None)
            if file.kind == "python":
                parameter_index.skip(package.path)
            issues.append(
                WorkspaceDiagnosticIssue(
                    file.path, "read_error", error.strerror or type(error).__name__
                )
            )
            continue
        except (ValueError, RecursionError, SyntaxError):
            unused.pop(package.path, None)
            if file.kind == "python":
                parameter_index.skip(package.path)
            code: Literal["unsupported_python", "unsupported_cpp"] = (
                "unsupported_cpp" if file.kind == "cpp" else "unsupported_python"
            )
            issues.append(
                WorkspaceDiagnosticIssue(
                    file.path,
                    code,
                    "Workspace source could not be parsed.",
                )
            )
            continue
        relative = PurePosixPath(file.path).relative_to(package.path)
        if package.path in unused:
            unused[package.path] = unreferenced(
                unused[package.path], decoded, cpp=file.kind == "cpp"
            )
        diagnostics.extend(
            _source_diagnostics(
                package,
                file.path,
                references,
                local_dependencies.get(package.name, ()),
                package_names,
                launch_file
                and package.path in installs_launch
                and relative.parts[0] == "launch",
            )
        )
        diagnostics.extend(
            _launch_executable_diagnostics(package, file.path, launch_findings)
        )
        diagnostics.extend(
            WorkspaceDiagnostic(
                "DEP-008",
                f"Launch references parameter file {item.path!r}, which is missing "
                + (
                    "from the declared Python config install."
                    if item.python_install
                    else "from the declared CMake config directory."
                ),
                file.path,
                item.line,
                item.col,
                package.manifest_path,
            )
            for item in parameter_findings
        )
        diagnostics.extend(
            WorkspaceDiagnostic(
                item.code,
                item.detail,
                file.path,
                item.line,
                item.col,
                package.manifest_path,
                severity="error"
                if item.code in {"CONC-001", "CONC-002"}
                else "warning",
            )
            for item in findings
        )
    diagnostics.extend(
        WorkspaceDiagnostic(
            item.code,
            item.detail,
            item.path,
            item.line,
            item.col,
            packages[item.package_path].manifest_path,
            severity="warning",
        )
        for item in (*parameter_index.conflicts(workspace), *parameter_scopes)
    )
    for package_path, names in unused.items():
        if not names:
            continue
        package = packages[package_path]
        path = package.manifest_path
        try:
            content = read_workspace_file(workspace.root, path, MAX_MANIFEST_BYTES)
            if _parse_manifest(content, package_path, path) != package:
                continue
            if any(
                item.tag != "build_type"
                for item in ET.fromstring(content).findall("./export/*")
            ):
                continue
            anchors = _manifest_anchors(
                content, {("exec_depend", name) for name in names}
            )
        except (OSError, ValueError, LookupError, ET.ParseError, expat.ExpatError):
            continue
        diagnostics.extend(
            WorkspaceDiagnostic(
                "DEP-002",
                f"No reference to ROS interface package {name!r} was found in the "
                "observed source or packaging files. Review this runtime dependency.",
                path,
                line,
                col,
                path,
                severity="info",
            )
            for name, line, col in anchors
        )
    return WorkspaceDiagnostics(
        tuple(
            sorted(
                diagnostics,
                key=lambda item: (item.path, item.line, item.col, item.code),
            )
        ),
        tuple(issues),
    )
