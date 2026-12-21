"""Find literal ROS launch executables using explicit local packaging evidence."""

import ast
import configparser
import posixpath
import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from fnmatch import fnmatchcase
from pathlib import PurePosixPath
from typing import TYPE_CHECKING, Literal
from xml.parsers import expat

from yaml import YAMLError

from ._launch_frontend import MAX_LAUNCH_BYTES, read_frontend_launch
from ._paths import read_workspace_file
from ._python import PythonBindings, _literal_declarations, _writes
from .scanner import WorkspacePackage, WorkspaceScan

if TYPE_CHECKING:
    from .diagnostics import _Command

_EXECUTABLE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+-]{0,127}")
_ENTRY_TARGET = re.compile(
    r"([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*):[A-Za-z_][A-Za-z0-9_]*"
)
_LAUNCH_NODES = {"launch_ros.actions.Node", "launch_ros.actions.LifecycleNode"}
_PATH_JOIN = "launch.substitutions.PathJoinSubstitution"
_PACKAGE_SHARE = "launch_ros.substitutions.FindPackageShare"
_PARAMETER_FILENAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,123}\.ya?ml")
_MAX_SETUP_BYTES = 512 * 1024
_MAX_DATA_DESTINATION = 4096
_CMAKE_COMMANDS = {
    "cmake_minimum_required",
    "project",
    "find_package",
    "add_executable",
    "ament_target_dependencies",
    "install",
    "ament_package",
}
_CMAKE_FIND_PACKAGES = {"ament_cmake", "rclcpp", "std_msgs"}
_CMAKE_TARGET = re.compile(r"[a-z][A-Za-z0-9_.+-]{0,127}")
_CMAKE_PATH = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+/-]*")


@dataclass(frozen=True)
class MissingLaunchExecutable:
    package: str
    executable: str
    metadata_path: str
    build_type: Literal["ament_python", "ament_cmake"]
    line: int
    col: int


@dataclass(frozen=True)
class MissingLaunchParameter:
    path: str
    line: int
    col: int
    python_install: bool = False


@dataclass(frozen=True)
class _PythonScripts:
    filename: str
    entries: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class _ConfigInstall:
    explicit: dict[str, set[PurePosixPath]]
    patterns: set[tuple[str, str]]

    def candidates(self, filename: str) -> set[PurePosixPath]:
        # DEP-009 inventories only conventional resource folders. A glob may
        # install from elsewhere. Probe only the basename used by the launch.
        return self.explicit.get(filename, set()) | {
            PurePosixPath(folder, filename)
            for folder, mask in self.patterns
            if fnmatchcase(filename, mask)
        }


def _stable_bindings(module: ast.Module, targets: set[str]) -> PythonBindings | None:
    bindings = PythonBindings(module)
    for node in ast.walk(module):
        if isinstance(node, ast.alias) and node.name == "*":
            return None
        if isinstance(node, ast.Attribute) and isinstance(
            node.ctx, (ast.Store, ast.Del)
        ):
            path = bindings.qualified(node)
            if any(
                target == path or target.startswith(path + ".") for target in targets
            ):
                return None
    return bindings


def _keyword_arguments(call: ast.Call) -> dict[str, ast.expr] | None:
    named: dict[str, ast.expr] = {}
    for item in call.keywords:
        if item.arg is None or item.arg in named:
            return None
        named[item.arg] = item.value
    return named


def _string(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _data_destination(node: ast.expr, constants: dict[str, str]) -> str | None:
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = _data_destination(node.left, constants)
        right = _data_destination(node.right, constants)
        if (
            left is not None
            and right is not None
            and len(left) + len(right) <= _MAX_DATA_DESTINATION
        ):
            return left + right
        return None
    value = constants.get(node.id) if isinstance(node, ast.Name) else _string(node)
    return value if value is not None and len(value) <= _MAX_DATA_DESTINATION else None


def _setup_path(
    node: ast.expr, constants: dict[str, str], bindings: PythonBindings
) -> str | None:
    if not isinstance(node, ast.Call):
        return _data_destination(node, constants)
    if (
        bindings.qualified(node.func) != "os.path.join"
        or not node.args
        or node.keywords
    ):
        return None
    parts = []
    for argument in node.args:
        part = _data_destination(argument, constants)
        if not part or part.startswith("/") or ".." in PurePosixPath(part).parts:
            return None
        parts.append(part)
    if sum(map(len, parts)) + len(parts) - 1 > _MAX_DATA_DESTINATION:
        return None
    return posixpath.join(*parts)


def _share_data_files(
    node: ast.expr, constants: dict[str, str], bindings: PythonBindings
) -> tuple[tuple[PurePosixPath, ast.expr], ...] | None:
    if not isinstance(node, (ast.List, ast.Tuple)):
        return None
    entries = []
    for pair in node.elts:
        if not isinstance(pair, (ast.List, ast.Tuple)) or len(pair.elts) != 2:
            return None
        destination = _setup_path(pair.elts[0], constants, bindings)
        parts = PurePosixPath(destination or "").parts
        if (
            destination is None
            or "\\" in destination
            or not parts
            or parts[0] != "share"
            or ".." in parts
        ):
            return None
        entries.append((PurePosixPath(*parts), pair.elts[1]))
    return tuple(entries)


def _setup_arguments(
    module: ast.Module, *, conventional_layout: bool = False
) -> dict[str, ast.expr] | None:
    target = "setuptools.setup"
    bindings = _stable_bindings(module, {target, "os.path.join"})
    if bindings is None:
        return None
    setup_calls = [
        node
        for node in ast.walk(module)
        if isinstance(node, ast.Call) and bindings.qualified(node.func) == target
    ]
    if len(setup_calls) != 1:
        return None
    call = setup_calls[0]
    if call.args or not any(
        isinstance(statement, ast.Expr) and statement.value is call
        for statement in module.body
    ):
        return None
    arguments = _keyword_arguments(call)
    if arguments is None or arguments.keys() & {
        "cmdclass",
        "distclass",
        "scripts",
        "setup_requires",
    }:
        return None
    if (data_files := arguments.get("data_files")) is not None:
        constants = _literal_declarations(module.body, _writes(ast.walk(module)))
        if _share_data_files(data_files, constants, bindings) is None:
            return None
    if conventional_layout and arguments.keys() & {"package_dir", "py_modules"}:
        return None
    return arguments


def _script_text(node: ast.expr, constants: dict[str, str]) -> str | None:
    if not isinstance(node, ast.JoinedStr):
        return _data_destination(node, constants)
    parts = []
    for value in node.values:
        if isinstance(value, ast.FormattedValue):
            if (
                value.conversion != -1
                or value.format_spec is not None
                or not isinstance(value.value, ast.Name)
            ):
                return None
            part = constants.get(value.value.id)
        else:
            part = _string(value)
        if part is None:
            return None
        parts.append(part)
    if sum(map(len, parts)) > _MAX_DATA_DESTINATION:
        return None
    return "".join(parts)


def _script_entries(lines: list[str]) -> tuple[tuple[str, str], ...] | None:
    entries = {}
    for line in lines:
        name, separator, target = line.partition("=")
        name, target = name.strip(), target.strip()
        if (
            not separator
            or len(line.splitlines()) != 1
            or not _EXECUTABLE.fullmatch(name)
            or not _ENTRY_TARGET.fullmatch(target)
            or name in entries
        ):
            return None
        entries[name] = target
    return tuple(entries.items())


def _console_script_targets(
    module: ast.Module, *, conventional_layout: bool = False
) -> tuple[tuple[str, str], ...] | None:
    arguments = _setup_arguments(module, conventional_layout=conventional_layout)
    if arguments is None:
        return None
    groups = arguments.get("entry_points")
    if not isinstance(groups, ast.Dict):
        return None
    names = [_string(key) for key in groups.keys]
    if (
        None in names
        or len(set(names)) != len(names)
        or "console_scripts" not in names
        or "gui_scripts" in names
    ):
        return None
    scripts = groups.values[names.index("console_scripts")]
    parts = _resource_lists(scripts)
    if parts is None:
        return None
    writes = _writes(ast.walk(module))
    reads = Counter(
        node.id
        for node in ast.walk(module)
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
    )
    # Only accept literal collections with a single consumer. A second read
    # could pass an alias to code that appends another entry before setup().
    collections = {
        statement.targets[0].id: statement.value
        for statement in module.body
        if isinstance(statement, ast.Assign)
        and len(statement.targets) == 1
        and isinstance(statement.targets[0], ast.Name)
        and reads[statement.targets[0].id] == writes[statement.targets[0].id] == 1
    }
    lines = []
    for part in parts:
        source = collections.get(part.id) if isinstance(part, ast.Name) else part
        if (
            not isinstance(source, (ast.List, ast.Tuple))
            or source.lineno > part.lineno
            or isinstance(source, ast.Tuple)
            and part is not scripts
        ):
            return None
        constants = _literal_declarations(
            [stmt for stmt in module.body if stmt.lineno < source.lineno], writes
        )
        for entry in source.elts:
            text = _script_text(entry, constants)
            if text is None:
                return None
            lines.append(text)
    return _script_entries(lines)


def _declarative_script_targets(
    module: ast.Module,
    config: configparser.ConfigParser,
    *,
    conventional_layout: bool,
) -> tuple[tuple[str, str], ...] | None:
    arguments = _setup_arguments(module, conventional_layout=conventional_layout)
    value = config.get("options.entry_points", "console_scripts", fallback=None)
    if (
        value is None
        or arguments is None
        or arguments.keys() & {"entry_points", "options"}
    ):
        return None
    return _script_entries([line for line in value.splitlines() if line.strip()])


def _console_scripts(module: ast.Module) -> frozenset[str] | None:
    entries = _console_script_targets(module)
    return frozenset(name for name, _ in entries) if entries is not None else None


def _literal_path(value: str) -> PurePosixPath | None:
    if not _CMAKE_PATH.fullmatch(value):
        return None
    path = PurePosixPath(value)
    return path if ".." not in path.parts else None


def _resource_lists(expression: ast.expr) -> list[ast.expr] | None:
    """Flatten bounded list concatenations. glob() returns a list, never a tuple."""
    pending = [expression]
    parts: list[ast.expr] = []
    while pending:
        item = pending.pop()
        if isinstance(item, ast.BinOp) and isinstance(item.op, ast.Add):
            pending.extend((item.right, item.left))
            if len(pending) + len(parts) > 32:
                return None
        elif isinstance(item, ast.Tuple) and item is not expression:
            return None
        else:
            parts.append(item)
    return parts


def _python_resource_sources(
    expression: ast.expr,
    bindings: PythonBindings,
    constants: dict[str, str],
    resources: set[PurePosixPath],
) -> tuple[set[PurePosixPath], tuple[str, str] | None] | None:
    if isinstance(expression, (ast.List, ast.Tuple)):
        files = set()
        for item in expression.elts:
            source = _literal_path(_setup_path(item, constants, bindings) or "")
            if source is None:
                return None
            files.add(source)
        return files, None
    if (
        not isinstance(expression, ast.Call)
        or bindings.qualified(expression.func) != "glob.glob"
        or len(expression.args) != 1
        or expression.keywords
    ):
        return None
    mask_arg = expression.args[0]
    pattern = (
        _setup_path(mask_arg, constants, bindings)
        if isinstance(mask_arg, ast.Call)
        else _string(mask_arg)
    ) or ""
    folder, _, mask = pattern.partition("/")
    if (
        not re.fullmatch(r"[a-z][A-Za-z0-9_-]{0,254}", folder)
        or not 1 <= len(mask) <= 255
        or not re.fullmatch(r"(?:[A-Za-z0-9_.*?-]|\[[A-Za-z0-9_]+\])+", mask)
    ):
        return None
    matches = {
        item
        for item in resources
        if item.parent == PurePosixPath(folder)
        and (not item.name.startswith(".") or mask.startswith("."))
        and fnmatchcase(item.name, mask)
    }
    return matches, (folder, mask)


def _cmake_install(
    args: tuple[str, ...], package: str, targets: set[str]
) -> set[str] | None:
    if len(args) < 4 or args[-2] != "DESTINATION":
        return None
    kind, *entries = args[:-2]
    destination = _literal_path(args[-1].replace("${PROJECT_NAME}", package))
    if destination is None:
        return None
    libexec = destination == PurePosixPath("lib", package)
    if kind == "TARGETS":
        if entries[-1] == "RUNTIME":
            entries.pop()
        if not entries or not targets.issuperset(entries):
            return None
        return set(entries) if libexec else set()
    paths = [None if entry.isupper() else _literal_path(entry) for entry in entries]
    if any(path is None for path in paths):
        return None
    if kind == "PROGRAMS":
        return {path.name for path in paths if path is not None} if libexec else set()
    if kind in {"DIRECTORY", "FILES"} and destination.parts[0] == "share":
        return set()
    return None


def _installed_cmake_targets(
    package: str, commands: tuple["_Command", ...], local_packages: set[str]
) -> tuple[frozenset[str], dict[str, tuple[str, ...]]] | None:
    # Parsing a literal install is insufficient evidence when commands can register
    # another install hook, change the output name, or run in a conditional scope.
    if any(
        item.scoped or item.has_bracket_arguments or item.name not in _CMAKE_COMMANDS
        for item in commands
    ):
        return None
    if (
        len(commands) < 4
        or commands[0].name != "cmake_minimum_required"
        or commands[1].name != "project"
        or commands[-1].name != "ament_package"
        or [item.args for item in commands if item.name == "project"] != [(package,)]
        or [item.args for item in commands if item.name == "ament_package"] != [()]
    ):
        return None
    find = {item.args for item in commands if item.name == "find_package"}
    dependencies = _CMAKE_FIND_PACKAGES - local_packages
    if ("ament_cmake", "REQUIRED") not in find or not find <= {
        (name, "REQUIRED") for name in dependencies
    }:
        return None
    targets: dict[str, tuple[str, ...]] = {}
    installed: set[str] = set()
    installed_targets: set[str] = set()
    installed_programs: set[str] = set()
    for item in commands:
        args = item.args
        if item.name == "add_executable":
            if (
                len(args) < 2
                or not _CMAKE_TARGET.fullmatch(args[0])
                or args[0] in targets
                or any(
                    _literal_path(source) is None
                    or PurePosixPath(source).suffix not in {".c", ".cc", ".cpp", ".cxx"}
                    for source in args[1:]
                )
            ):
                return None
            targets[args[0]] = args[1:]
        elif item.name == "install":
            names = _cmake_install(args, package, set(targets))
            if names is None:
                return None
            installed.update(names)
            if args[0] == "TARGETS":
                installed_targets.update(names)
            elif args[0] == "PROGRAMS":
                installed_programs.update(names)
        elif item.name == "ament_target_dependencies" and not (
            len(args) >= 2
            and args[0] in targets
            and all((dependency, "REQUIRED") in find for dependency in args[1:])
        ):
            return None
    if not (targets or installed):
        return None
    return frozenset(installed), {
        name: sources
        for name, sources in targets.items()
        if name in installed_targets and name not in installed_programs
    }


def _installed_cmake(
    package: str, commands: tuple["_Command", ...], local_packages: set[str]
) -> frozenset[str] | None:
    result = _installed_cmake_targets(package, commands, local_packages)
    return result[0] if result is not None else None


def _installs_config_directory(package: str, commands: tuple["_Command", ...]) -> bool:
    """Recognize a closed install layout whose config files come only from config/."""
    installed = False
    for command in commands:
        if command.name != "install":
            continue
        kind, *sources, _, destination = command.args
        destination = destination.replace("${PROJECT_NAME}", package)
        if kind in {"TARGETS", "PROGRAMS"} and destination == f"lib/{package}":
            continue
        if (
            kind != "DIRECTORY"
            or destination != f"share/{package}"
            or not set(sources).issubset({"config", "launch", "urdf"})
        ):
            return False
        installed |= "config" in sources
    return installed


class LaunchExecutableIndex:
    def __init__(self, workspace: WorkspaceScan) -> None:
        counts = Counter(package.name for package in workspace.packages)
        self._packages = {
            package.name: package
            for package in workspace.packages
            if counts[package.name] == 1
            and package.build_type in {"ament_python", "ament_cmake"}
        }
        self._local_packages = set(counts)
        self._root = workspace.root
        self._executables: dict[str, frozenset[str] | None] = {}
        self._python_metadata: dict[str, str] = {}
        self._packages_with_config: set[str] = set()
        self._installed_config: set[str] = set()
        self._python_config_sources: dict[str, _ConfigInstall] = {}
        for file in workspace.files:
            if (
                file.package_path is not None
                and file.kind == "parameter_yaml_candidate"
            ):
                relative = PurePosixPath(file.path).relative_to(file.package_path)
                if relative.parts[0] == "config":
                    self._packages_with_config.add(file.package_path)

    def record_cmake(
        self, package: WorkspacePackage, commands: tuple["_Command", ...]
    ) -> None:
        if package.build_type == "ament_cmake" and package.name in self._packages:
            result = _installed_cmake(package.name, commands, self._local_packages)
            self._executables[package.name] = result
            if (
                result is not None
                and package.path in self._packages_with_config
                and _installs_config_directory(package.name, commands)
            ):
                self._installed_config.add(package.name)

    def _read_optional(self, setup_path: PurePosixPath) -> bytes | None:
        try:
            return read_workspace_file(
                self._root, setup_path.as_posix(), _MAX_SETUP_BYTES
            )
        except FileNotFoundError:
            return None

    def _setup_config(
        self, location: PurePosixPath
    ) -> configparser.ConfigParser | None:
        if self._read_optional(location / "pyproject.toml") is not None:
            raise ValueError("Project metadata can change the install layout")
        config = self._read_optional(location / "setup.cfg")
        if config is None:
            return None
        parsed = configparser.ConfigParser(interpolation=None)
        parsed.read_string(config.decode("utf-8-sig"))
        accepted = {
            "develop": {"script_dir", "install_scripts"},
            "install": {"script_dir", "install_scripts"},
            "options.entry_points": {"console_scripts"},
            "tool:pytest": {"testpaths"},
        }
        if parsed.defaults() or any(
            section not in accepted or parsed[section].keys() - accepted[section]
            for section in parsed.sections()
        ):
            raise ValueError("Setup configuration can change the install layout")
        return parsed

    def installed_parameter_file(
        self, package: str, executable: str, filename: str
    ) -> tuple[str, str] | None:
        scripts = self._executables.get(package)
        if (
            package not in self._installed_config
            or scripts is None
            or executable not in scripts
        ):
            return None
        package_path = self._packages[package].path
        path = (PurePosixPath(package_path) / "config" / filename).as_posix()
        return package_path, path

    def _installed_script_targets(
        self, package: WorkspacePackage, *, conventional_layout: bool = False
    ) -> _PythonScripts | None:
        location = PurePosixPath(package.path)
        try:
            parsed = self._setup_config(location)
            script_dir = f"$base/lib/{package.name}"
            if conventional_layout and (
                parsed is None
                or parsed.get("develop", "script_dir", fallback=None) != script_dir
                or parsed.get("install", "install_scripts", fallback=None) != script_dir
            ):
                return None
            setup = self._read_optional(location / "setup.py")
            if setup is not None:
                module = ast.parse(setup.decode("utf-8-sig"))
                if parsed is not None and parsed.has_section("options.entry_points"):
                    targets = _declarative_script_targets(
                        module, parsed, conventional_layout=conventional_layout
                    )
                    filename = "setup.cfg"
                else:
                    targets = _console_script_targets(
                        module, conventional_layout=conventional_layout
                    )
                    filename = "setup.py"
                if targets is not None:
                    return _PythonScripts(filename, targets)
        except (OSError, ValueError, SyntaxError, RecursionError, configparser.Error):
            pass
        return None

    def missing_python_resources(
        self, package: WorkspacePackage, resources: set[PurePosixPath]
    ) -> tuple[ast.expr, set[PurePosixPath]] | None:
        if package.name not in self._packages:
            return None
        location = PurePosixPath(package.path)
        try:
            self._setup_config(location)
            setup = self._read_optional(location / "setup.py")
            if setup is None:
                return None
            module = ast.parse(setup.decode("utf-8-sig"))
            arguments = _setup_arguments(module)
            if arguments is None or "options" in arguments:
                return None
            data_files = arguments.get("data_files")
            constants = _literal_declarations(module.body, _writes(ast.walk(module)))
            if data_files is None:
                name = arguments.get("name")
                if (
                    name is not None
                    and _data_destination(name, constants) == package.name
                ):
                    return name, resources
                return None
            bindings = _stable_bindings(module, {"glob.glob", "os.path.join"})
            if bindings is None or any(
                isinstance(node, ast.Call)
                and bindings.qualified(node.func) in {"os.chdir", "os.fchdir"}
                for node in ast.walk(module)
            ):
                return None
            entries = _share_data_files(data_files, constants, bindings)
            if entries is None:
                return None
            share = PurePosixPath("share", package.name)
            covered = set()
            config_sources: dict[str, set[PurePosixPath]] = {}
            has_config = False
            config_globs: set[tuple[str, str]] = set()
            for destination, expression in entries:
                parts = _resource_lists(expression)
                if parts is None:
                    return None
                for part in parts:
                    parsed = _python_resource_sources(
                        part, bindings, constants, resources
                    )
                    if parsed is None:
                        return None
                    sources, pattern = parsed
                    if destination.is_relative_to(share):
                        covered.update(sources)
                    if destination == share / "config":
                        has_config = True
                        if pattern is not None:
                            config_globs.add(pattern)
                        else:
                            for source in sources:
                                config_sources.setdefault(source.name, set()).add(
                                    source
                                )
            if has_config:
                self._python_config_sources[package.name] = _ConfigInstall(
                    config_sources, config_globs
                )
            return data_files, resources - covered
        except (OSError, ValueError, SyntaxError, RecursionError, configparser.Error):
            return None

    def _installed_scripts(self, package: WorkspacePackage) -> frozenset[str] | None:
        metadata = self._installed_script_targets(package)
        if metadata is None:
            return None
        self._python_metadata[package.name] = metadata.filename
        return frozenset(name for name, _ in metadata.entries)

    def _missing_executable(
        self, package_name: str, name: str, line: int, col: int
    ) -> MissingLaunchExecutable | None:
        package = self._packages.get(package_name)
        if package is None or not _EXECUTABLE.fullmatch(name):
            return None
        build_type: Literal["ament_python", "ament_cmake"]
        if package.build_type == "ament_python":
            build_type = "ament_python"
            if package_name not in self._executables:
                self._executables[package_name] = self._installed_scripts(package)
        elif package.build_type == "ament_cmake":
            build_type = "ament_cmake"
        else:
            return None
        scripts = self._executables.get(package_name)
        if scripts is None or name in scripts:
            return None
        metadata_name = (
            self._python_metadata[package_name]
            if build_type == "ament_python"
            else "CMakeLists.txt"
        )
        return MissingLaunchExecutable(
            package_name,
            name,
            (PurePosixPath(package.path) / metadata_name).as_posix(),
            build_type,
            line,
            col,
        )

    def check(self, module: ast.Module) -> Iterator[MissingLaunchExecutable]:
        bindings = _stable_bindings(module, _LAUNCH_NODES)
        if bindings is None:
            return
        for call in _launch_calls(module):
            if call.args or bindings.qualified(call.func) not in _LAUNCH_NODES:
                continue
            arguments = _keyword_arguments(call)
            if arguments is None:
                continue
            package_name = _string(arguments.get("package")) or ""
            executable = arguments.get("executable")
            name = _string(executable) or ""
            if executable is not None:
                finding = self._missing_executable(
                    package_name,
                    name,
                    executable.lineno,
                    executable.col_offset + 1,
                )
                if finding is not None:
                    yield finding

    def check_frontend(self, path: str) -> Iterator[MissingLaunchExecutable]:
        try:
            source = read_workspace_file(self._root, path, MAX_LAUNCH_BYTES)
            tags = read_frontend_launch(source, xml=path.endswith(".xml"))
        except (OSError, ValueError, RecursionError, expat.ExpatError, YAMLError):
            return
        for tag in tags:
            if (
                tag.name != "node"
                or tag.executable_anchor is None
                or {"if", "unless"} & tag.attributes.keys()
                or any(
                    child.name in {"pkg", "exec", "if", "unless"}
                    for child in tag.children
                )
            ):
                continue
            finding = self._missing_executable(
                tag.attributes.get("pkg", ""),
                tag.attributes.get("exec", ""),
                *tag.executable_anchor,
            )
            if finding is not None:
                yield finding

    def missing_parameters(
        self, module: ast.Module
    ) -> Iterator[MissingLaunchParameter]:
        if not self._installed_config and not self._python_config_sources:
            return
        bindings = _stable_bindings(
            module, _LAUNCH_NODES | {_PATH_JOIN, _PACKAGE_SHARE}
        )
        entry = _launch_entry(module)
        if bindings is None or entry is None:
            return
        writes = _writes(ast.walk(entry))
        locals_by_name = {
            statement.targets[0].id: statement.value
            for statement in entry.body
            if isinstance(statement, ast.Assign)
            and len(statement.targets) == 1
            and isinstance(statement.targets[0], ast.Name)
            and writes[statement.targets[0].id] == 1
        }
        reported: set[MissingLaunchParameter] = set()
        for call in _launch_calls(module):
            if call.args or bindings.qualified(call.func) not in _LAUNCH_NODES:
                continue
            args = _keyword_arguments(call)
            if args is None:
                continue
            package_name = _string(args.get("package")) or ""
            parameters = args.get("parameters")
            python_sources = self._python_config_sources.get(package_name)
            if not isinstance(parameters, (ast.List, ast.Tuple)):
                continue
            if package_name not in self._installed_config and python_sources is None:
                continue
            package = self._packages[package_name]
            for value in parameters.elts:
                path_expr = (
                    locals_by_name.get(value.id)
                    if isinstance(value, ast.Name)
                    else value
                )
                if path_expr is None or path_expr.lineno > value.lineno:
                    continue
                resource = _parameter_filename(path_expr, bindings, package_name)
                if resource is None:
                    continue
                filename, anchor = resource
                location = PurePosixPath(package.path)
                path = (location / "config" / filename).as_posix()
                source_path: str | None = path
                if python_sources is not None:
                    sources = python_sources.candidates(filename)
                    if len(sources) > 1:
                        continue
                    path = f"share/{package_name}/config/{filename}"
                    source_path = (
                        (location / next(iter(sources))).as_posix() if sources else None
                    )
                if source_path is not None:
                    try:
                        read_workspace_file(self._root, source_path, 0)
                    except FileNotFoundError:
                        pass
                    except (OSError, ValueError):
                        continue
                    else:
                        continue
                finding = MissingLaunchParameter(
                    path,
                    anchor.lineno,
                    anchor.col_offset + 1,
                    python_sources is not None,
                )
                if finding not in reported:
                    reported.add(finding)
                    yield finding


def _parameter_filename(
    node: ast.expr, bindings: PythonBindings, package: str
) -> tuple[str, ast.Constant] | None:
    if (
        not isinstance(node, ast.Call)
        or bindings.qualified(node.func) != _PATH_JOIN
        or len(node.args) != 1
        or node.keywords
        or not isinstance(node.args[0], (ast.List, ast.Tuple))
        or len(node.args[0].elts) != 3
    ):
        return None
    share, folder, filename = node.args[0].elts
    if (
        not isinstance(share, ast.Call)
        or bindings.qualified(share.func) != _PACKAGE_SHARE
        or len(share.args) != 1
        or share.keywords
        or _string(share.args[0]) != package
        or _string(folder) != "config"
        or not isinstance(filename, ast.Constant)
        or not isinstance(filename.value, str)
        or not _PARAMETER_FILENAME.fullmatch(filename.value)
    ):
        return None
    return filename.value, filename


def _launch_entry(module: ast.Module) -> ast.FunctionDef | None:
    entries = [
        item
        for item in module.body
        if isinstance(item, ast.FunctionDef)
        and item.name == "generate_launch_description"
    ]
    if len(entries) == 1 and not entries[0].decorator_list:
        return entries[0]
    return None


def _launch_calls(module: ast.Module) -> Iterator[ast.Call]:
    entry = _launch_entry(module)
    if entry is None:
        return
    pending: list[ast.AST] = list(entry.body)
    while pending:
        node = pending.pop()
        if isinstance(
            node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda)
        ):
            continue
        if isinstance(node, ast.Call):
            yield node
        pending.extend(ast.iter_child_nodes(node))
