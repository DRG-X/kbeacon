"""Resolve conservative ROS package ownership for literal Python and C++ references."""

import ast
import re
import sys
from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import PurePosixPath

from tree_sitter import Node

from ._syntax import text
from .scanner import WorkspaceScan

_INTERFACE_PACKAGES = {
    "action_msgs",
    "builtin_interfaces",
    "diagnostic_msgs",
    "example_interfaces",
    "geometry_msgs",
    "lifecycle_msgs",
    "nav_msgs",
    "rosgraph_msgs",
    "sensor_msgs",
    "std_msgs",
    "std_srvs",
    "tf2_msgs",
    "trajectory_msgs",
    "visualization_msgs",
}
_PYTHON_PACKAGES = {
    name: name
    for name in {
        "ament_index_python",
        "launch_ros",
        "message_filters",
        "rclpy",
        "rosidl_runtime_py",
        "tf2_geometry_msgs",
    }
    | _INTERFACE_PACKAGES
}
# The Python module and the ROS manifest have different names.
_PYTHON_PACKAGES["tf2_ros"] = "tf2_ros_py"
_LAUNCH_EXPORTS = {
    "LaunchContext",
    "LaunchDescription",
    "LaunchService",
    "actions",
    "conditions",
    "descriptions",
    "event_handlers",
    "events",
    "frontend",
    "substitutions",
    "utilities",
}
_CPP_PACKAGES = {
    "ament_index_cpp",
    "message_filters",
    "rclcpp",
    "rclcpp_action",
    "rclcpp_components",
    "rclcpp_lifecycle",
    "tf2",
    "tf2_geometry_msgs",
    "tf2_ros",
} | _INTERFACE_PACKAGES
_INTERFACE_SUFFIXES = {".msg", ".srv", ".action"}
_HEADER = re.compile(r"[A-Za-z_][\w]*(?:/[A-Za-z_][\w]*)+\.(?:h|hpp|hh|hxx)", re.ASCII)


@dataclass(frozen=True)
class SourceDependency:
    package: str
    reference: str
    line: int
    col: int


class SourceDependencyIndex:
    def __init__(self, workspace: WorkspaceScan) -> None:
        packages = {package.path: package.name for package in workspace.packages}
        counts = Counter(packages.values())
        self._local_modules: dict[str, set[str]] = defaultdict(set)
        self._providers: set[str] = set()
        self._interfaces: set[tuple[str, str]] = set()
        self._headers: dict[str, str] = {}
        self._cpp_paths: set[PurePosixPath] = set()
        for file in workspace.files:
            owner = file.package_path
            package = packages.get(owner) if owner is not None else None
            if owner is None or package is None:
                continue
            relative = PurePosixPath(file.path).relative_to(owner)
            parts = relative.parts
            if file.kind in {"python", "launch"} and relative.suffix == ".py":
                # Only conventional module roots establish Python ownership.
                modules = parts[1:] if parts[0] == "src" else parts
                if len(modules) == 1:
                    self._local_modules[owner].add(relative.stem)
                elif len(modules) == 2 and modules[1] == "__init__.py":
                    self._local_modules[owner].add(modules[0])
                if package in self._local_modules[owner] and counts[package] == 1:
                    self._providers.add(package)
            if file.kind == "cpp":
                self._cpp_paths.add(PurePosixPath(file.path))
                if (
                    len(parts) >= 3
                    and parts[:2] == ("include", package)
                    and counts[package] == 1
                ):
                    self._headers["/".join(parts[1:])] = package
            if (
                file.kind == "interface"
                and len(parts) == 2
                and relative.suffix in _INTERFACE_SUFFIXES
                and parts[0] == relative.suffix[1:]
                and counts[package] == 1
            ):
                namespace = parts[0]
                self._interfaces.add((package, namespace))
                self._headers[
                    f"{package}/{namespace}/{_snake_case(relative.stem)}.hpp"
                ] = package

    def python_owner(self, dotted: str, owner: str) -> str | None:
        first, _, rest = dotted.partition(".")
        segment = rest.partition(".")[0]
        if first in sys.stdlib_module_names or first in self._local_modules[owner]:
            return None
        if first in self._providers or (first, segment) in self._interfaces:
            return first
        if first == "launch" and segment in _LAUNCH_EXPORTS:
            return first
        if first in _INTERFACE_PACKAGES and segment not in {"msg", "srv", "action"}:
            return None
        return _PYTHON_PACKAGES.get(first)

    def cpp_owner(self, header: str, path: str, owner: str) -> str | None:
        if not _HEADER.fullmatch(header):
            return None
        if (
            PurePosixPath(path).parent / header in self._cpp_paths
            or PurePosixPath(owner) / "include" / header in self._cpp_paths
        ):
            return None
        if header in self._headers:
            return self._headers[header]
        first, _, rest = header.partition("/")
        if first in _INTERFACE_PACKAGES and rest.partition("/")[0] not in {
            "msg",
            "srv",
            "action",
        }:
            return None
        return first if first in _CPP_PACKAGES else None


def _snake_case(name: str) -> str:
    words = re.sub(r"(.)([A-Z][a-z]+)", r"\1_\2", name)
    return re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", words).lower()


def python_dependencies(
    module: ast.Module, index: SourceDependencyIndex, owner: str
) -> Iterator[SourceDependency]:
    pending = list(reversed(module.body))
    while pending:
        statement = pending.pop()
        if isinstance(statement, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            pending.extend(reversed(statement.body))
        elif isinstance(statement, ast.Import):
            for name in statement.names:
                package = index.python_owner(name.name, owner)
                if package is not None:
                    yield SourceDependency(
                        package, name.name, name.lineno, name.col_offset + 1
                    )
        elif (
            isinstance(statement, ast.ImportFrom)
            and statement.level == 0
            and statement.module
        ):
            for name in statement.names:
                package = index.python_owner(f"{statement.module}.{name.name}", owner)
                if package is not None:
                    yield SourceDependency(
                        package,
                        statement.module,
                        statement.lineno,
                        statement.col_offset + 1,
                    )
                    break


def _top_level_includes(root: Node, source: bytes) -> Iterator[Node]:
    members = [node for node in root.named_children if node.type != "comment"]
    if len(members) == 1:
        guard = members[0]
        directive = guard.child(0)
        children = [node for node in guard.named_children if node.type != "comment"]
        if (
            guard.type == "preproc_ifdef"
            and directive is not None
            and directive.type == "#ifndef"
            and guard.child_by_field_name("alternative") is None
            and len(children) >= 2
            and children[1].type == "preproc_def"
            and text(children[1].child_by_field_name("name"), source)
            == text(guard.child_by_field_name("name"), source)
        ):
            members = children[2:]
    return (node for node in members if node.type == "preproc_include")


def cpp_dependencies(
    root: Node, source: bytes, index: SourceDependencyIndex, path: str, owner: str
) -> Iterator[SourceDependency]:
    for include in _top_level_includes(root, source):
        argument = include.child_by_field_name("path")
        if argument is None or argument.type not in {
            "string_literal",
            "system_lib_string",
        }:
            continue
        header = text(argument, source)[1:-1]
        package = index.cpp_owner(header, path, owner)
        if package is not None:
            yield SourceDependency(
                package,
                header,
                include.start_point.row + 1,
                include.start_point.column + 1,
            )
