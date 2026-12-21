"""Find unreferenced interface dependencies in explicitly packaged ROS nodes."""

import ast
import re
from collections import Counter, defaultdict
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from ._launch_executables import _console_scripts, _installed_cmake_targets
from ._paths import read_workspace_file
from ._source_dependencies import _INTERFACE_PACKAGES
from .scanner import WorkspaceFile, WorkspacePackage, WorkspaceScan

if TYPE_CHECKING:
    from .diagnostics import _Command

_DYNAMIC_LOADING = re.compile(
    r"\b(?:__import__|importlib|rosidl_runtime_py|get_message|get_service|get_action|"
    r"exec|eval|ctypes|pkgutil|runpy)\b"
)
_DYNAMIC_CPP_LOADING = re.compile(
    r"\b(?:dlopen|dlsym|SharedLibrary|class_loader|pluginlib|"
    r"get_message_typesupport_handle|get_service_typesupport_handle)\b"
)
_CPP_INCLUDES = re.compile(r"^[ \t]*#[ \t]*include\b(.*)$", re.MULTILINE)
_PYTHON_FILES = {"manifest", "python_setup", "python"}
_CPP_FILES = {"manifest", "cmake", "cpp"}
_MAX_SETUP_BYTES = 512 * 1024


def unreferenced(candidates: set[str], source: str, *, cpp: bool = False) -> set[str]:
    if _DYNAMIC_LOADING.search(source):
        return set()
    if cpp and (
        _DYNAMIC_CPP_LOADING.search(source)
        or any(
            not directive.lstrip().startswith(('"', "<"))
            for directive in _CPP_INCLUDES.findall(source)
        )
    ):
        return set()
    return {
        name for name in candidates if not re.search(rf"\b{re.escape(name)}\b", source)
    }


def _cpp_candidates(
    package: WorkspacePackage,
    files: list[WorkspaceFile],
    commands: tuple["_Command", ...],
    package_names: set[str],
    wanted: set[str],
) -> set[str]:
    cmake_path = (PurePosixPath(package.path) / "CMakeLists.txt").as_posix()
    if (
        any(item.kind not in _CPP_FILES for item in files)
        or [item.path for item in files if item.kind == "cmake"] != [cmake_path]
        or any(
            item.name == "install" and item.args[:1] != ("TARGETS",)
            for item in commands
        )
    ):
        return set()
    build = _installed_cmake_targets(package.name, commands, package_names)
    if build is None:
        return set()
    _, installed = build
    listed = {source for sources in installed.values() for source in sources}
    observed = {
        PurePosixPath(item.path).relative_to(package.path).as_posix()
        for item in files
        if item.kind == "cpp"
    }
    if not listed or not listed <= observed:
        return set()
    # Every parsed CMake argument is considered, including build declarations.
    return unreferenced(wanted, " ".join(arg for item in commands for arg in item.args))


def candidate_dependencies(
    workspace: WorkspaceScan, cmake: dict[str, tuple["_Command", ...]]
) -> dict[str, set[str]]:
    """Select packages with a supported setuptools or CMake layout."""
    if workspace.issues:
        return {}
    by_package: dict[str, list[WorkspaceFile]] = defaultdict(list)
    for item in workspace.files:
        if item.package_path is not None:
            by_package[item.package_path].append(item)

    candidates: dict[str, set[str]] = {}
    package_names = {package.name for package in workspace.packages}
    for package in workspace.packages:
        if (
            package.build_type not in {"ament_python", "ament_cmake"}
            or package.group_dependencies
        ):
            continue
        counts = Counter(dependency.name for dependency in package.dependencies)
        wanted = {
            dependency.name
            for dependency in package.dependencies
            if dependency.name in _INTERFACE_PACKAGES
            and dependency.tag == "exec_depend"
            and dependency.condition is None
            and not dependency.version_constraints
            and counts[dependency.name] == 1
        }
        if not wanted:
            continue
        files = by_package[package.path]
        if package.build_type == "ament_cmake":
            cpp = _cpp_candidates(
                package, files, cmake.get(package.path, ()), package_names, wanted
            )
            if cpp:
                candidates[package.path] = cpp
            continue
        if not any(item.kind == "python" for item in files) or any(
            item.kind not in _PYTHON_FILES for item in files
        ):
            continue

        setup = (PurePosixPath(package.path) / "setup.py").as_posix()
        try:
            for item in files:
                if item.kind != "python_setup":
                    continue
                source = read_workspace_file(
                    workspace.root, item.path, _MAX_SETUP_BYTES
                ).decode("utf-8-sig")
                if item.path == setup and _console_scripts(ast.parse(source)) is None:
                    break
                wanted = unreferenced(wanted, source)
            else:
                if wanted and any(item.path == setup for item in files):
                    candidates[package.path] = wanted
        except (OSError, RecursionError, SyntaxError, ValueError):
            continue
    return candidates
