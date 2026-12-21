"""Associate literal launches with confined sources for locally installed executables."""

from collections import Counter
from dataclasses import dataclass
from pathlib import PurePosixPath

from ._launch_executables import (
    _ENTRY_TARGET,
    LaunchExecutableIndex,
    _installed_cmake_targets,
)
from ._paths import read_workspace_file
from .launch_graph import LaunchNode, extract_launch_graph
from .scanner import WorkspacePackage, WorkspaceScan


@dataclass(frozen=True)
class LaunchSource:
    node: LaunchNode
    source_file: str


def _python_sources(
    index: LaunchExecutableIndex, package: WorkspacePackage
) -> dict[str, str]:
    metadata = index._installed_script_targets(package, conventional_layout=True)
    entries = metadata.entries if metadata is not None else ()
    counts = Counter(name for name, _ in entries)
    sources = {}
    for executable, target in entries:
        if (
            counts[executable] != 1
            or (entry := _ENTRY_TARGET.fullmatch(target)) is None
        ):
            continue
        module = entry[1].split(".")
        if module[0] == package.name:
            sources[executable] = PurePosixPath(*module).with_suffix(".py").as_posix()
    return sources


def _cmake_sources(
    workspace: WorkspaceScan, package: WorkspacePackage, local_packages: set[str]
) -> dict[str, str]:
    from .diagnostics import _MAX_CMAKE_BYTES, _commands

    path = (PurePosixPath(package.path) / "CMakeLists.txt").as_posix()
    try:
        content = read_workspace_file(workspace.root, path, _MAX_CMAKE_BYTES)
        commands = tuple(_commands(content.decode("utf-8-sig")))
    except (OSError, ValueError):
        return {}
    installed = _installed_cmake_targets(package.name, commands, local_packages)
    if installed is None:
        return {}
    return {
        name: sources[0] for name, sources in installed[1].items() if len(sources) == 1
    }


def resolve_launch_sources(workspace: WorkspaceScan) -> tuple[LaunchSource, ...]:
    launch = extract_launch_graph(workspace)
    if not launch.nodes or workspace.issues:
        return ()
    identities = Counter(node.fqn for node in launch.nodes if node.fqn)
    ambiguous = {issue.path for issue in launch.issues}
    packages = {
        package.name: package
        for package in workspace.packages
        if package.build_type in {"ament_python", "ament_cmake"}
    }
    local_packages = {package.name for package in workspace.packages}
    source_owners = {
        item.path: item.package_path
        for item in workspace.files
        if item.kind in {"python", "cpp"}
    }
    index = LaunchExecutableIndex(workspace)
    executable_sources: dict[str, dict[str, str]] = {}
    found = []
    for node in launch.nodes:
        package_name = node.package
        if (
            node.fqn is None
            or identities[node.fqn] != 1
            or node.conditional
            or node.path in ambiguous
            or node.executable is None
            or package_name is None
            or package_name not in packages
        ):
            continue
        package = packages[package_name]
        if package.path not in executable_sources:
            executable_sources[package.path] = (
                _python_sources(index, package)
                if package.build_type == "ament_python"
                else _cmake_sources(workspace, package, local_packages)
            )
        relative_source = executable_sources[package.path].get(node.executable)
        if relative_source is None:
            continue
        source = (PurePosixPath(package.path) / relative_source).as_posix()
        if source_owners.get(source) == package.path:
            found.append(LaunchSource(node, source))
    return tuple(found)
