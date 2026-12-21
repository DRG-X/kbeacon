"""Read explicitly returned ROS launch nodes without importing workspace code."""

import ast
import math
import re
from dataclasses import dataclass
from typing import Literal
from xml.parsers import expat

import yaml

from ._launch_executables import (
    _EXECUTABLE,
    _LAUNCH_NODES,
    _launch_entry,
    _parameter_filename,
    _string,
)
from ._launch_frontend import MAX_LAUNCH_BYTES, LaunchTag, read_frontend_launch
from ._paths import read_workspace_file
from ._python import PythonBindings, _writes
from .scanner import PACKAGE_NAME, WorkspaceScan

_DESCRIPTIONS = {
    "launch.LaunchDescription",
    "launch.launch_description.LaunchDescription",
}
_ARGUMENT = "launch.actions.DeclareLaunchArgument"
_ROS_SEGMENT = r"[A-Za-z_][A-Za-z0-9_]*"
_NODE_NAME = re.compile(_ROS_SEGMENT)
_NAMESPACE = re.compile(rf"/?{_ROS_SEGMENT}(?:/{_ROS_SEGMENT})*")
_IDENTITY_REMAP = frozenset({"__node", "__name", "__ns"})
_PARAMETER_TARGET_ARGUMENTS = {
    "package",
    "executable",
    "name",
    "namespace",
    "parameters",
    "remappings",
    "output",
    "emulate_tty",
}
_SENSITIVE = re.compile(
    r"password|secret|credential|token|api[_-]?key|private[_-]?key", re.I
)
_FRONTEND_NODE_FIELDS = {
    "pkg": "package",
    "exec": "executable",
    "name": "name",
    "namespace": "namespace",
}
_FRONTEND_IDENTITY_FIELDS = {
    "arguments",
    "attributes",
    "namespace",
    "name",
    "remappings",
    "actions",
}

ParameterType = Literal["bool", "integer", "double", "string", "array", "unknown"]


@dataclass(frozen=True)
class LaunchParameter:
    name: str
    type: ParameterType
    value: bool | int | float | None


@dataclass(frozen=True)
class LaunchNode:
    path: str
    line: int
    col: int
    package: str | None
    executable: str | None
    name: str | None
    namespace: str | None
    fqn: str | None
    conditional: bool
    remappings: tuple[tuple[str, str], ...]
    parameters: tuple[LaunchParameter, ...]
    unresolved: tuple[str, ...]


@dataclass(frozen=True)
class LaunchIssue:
    path: str
    detail: str


@dataclass(frozen=True)
class LaunchGraph:
    nodes: tuple[LaunchNode, ...]
    issues: tuple[LaunchIssue, ...]


def _action_sequence(
    module: ast.Module, bindings: PythonBindings
) -> tuple[list[ast.expr], dict[str, ast.expr]] | None:
    entry = _launch_entry(module)
    if entry is None or any(
        isinstance(node, ast.alias) and node.name == "*" for node in ast.walk(module)
    ):
        return None
    writes = _writes(ast.walk(module))
    values: dict[str, ast.expr] = {}
    for statement in (*module.body, *entry.body[:-1]):
        if statement is entry or (
            statement in module.body
            and isinstance(statement, (ast.Import, ast.ImportFrom))
        ):
            continue
        if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
            target = statement.targets[0]
            if isinstance(target, ast.Name) and writes[target.id] == 1:
                values[target.id] = statement.value
                continue
        if not (
            isinstance(statement, ast.Expr) and _string(statement.value) is not None
        ):
            return None
    last = entry.body[-1]
    returned = _resolve(last.value, values) if isinstance(last, ast.Return) else None
    if (
        not isinstance(returned, ast.Call)
        or bindings.qualified(returned.func) not in _DESCRIPTIONS
        or len(returned.args) != 1
        or returned.keywords
    ):
        return None
    actions = _resolve(returned.args[0], values)
    if not isinstance(actions, (ast.List, ast.Tuple)):
        return None
    return actions.elts, values


def _resolve(
    expression: ast.expr | None, bindings: dict[str, ast.expr]
) -> ast.expr | None:
    visited = set()
    while isinstance(expression, ast.Name):
        if expression.id in visited:
            return None
        visited.add(expression.id)
        value = bindings.get(expression.id)
        if value is None or (value.lineno, value.col_offset) >= (
            expression.lineno,
            expression.col_offset,
        ):
            return None
        expression = value
    return expression


def _remaps(expression: ast.expr | None) -> tuple[tuple[tuple[str, str], ...], bool]:
    if not isinstance(expression, (ast.List, ast.Tuple)):
        return (), False
    remappings = []
    for item in expression.elts:
        if not isinstance(item, (ast.List, ast.Tuple)) or len(item.elts) != 2:
            return (), False
        source, target = (_string(part) for part in item.elts)
        if (
            not source
            or not target
            or not source.isprintable()
            or not target.isprintable()
        ):
            return (), False
        remappings.append((source, target))
    return tuple(remappings), True


def _parameter(name: str, expression: ast.expr) -> LaunchParameter:
    # Preserve useful numeric overrides while keeping string values in source.
    if isinstance(expression, ast.Constant):
        value = expression.value
        redacted = _SENSITIVE.search(name) is not None
        if isinstance(value, bool):
            return LaunchParameter(name, "bool", None if redacted else value)
        if isinstance(value, int) and -(2**63) <= value < 2**63:
            return LaunchParameter(name, "integer", None if redacted else value)
        if isinstance(value, float) and math.isfinite(value):
            return LaunchParameter(name, "double", None if redacted else value)
        if isinstance(value, str):
            return LaunchParameter(name, "string", None)
    if isinstance(expression, (ast.List, ast.Tuple)):
        return LaunchParameter(name, "array", None)
    return LaunchParameter(name, "unknown", None)


def _parameters(
    expression: ast.expr | None,
) -> tuple[tuple[LaunchParameter, ...], bool]:
    if not isinstance(expression, (ast.List, ast.Tuple)):
        return (), False
    parameters = {}
    complete = True
    for item in expression.elts:
        if not isinstance(item, ast.Dict):
            complete = False
            continue
        for key, value in zip(item.keys, item.values):
            name = _string(key)
            if (
                not name
                or len(name) > 256
                or not name.isprintable()
                or name in parameters
            ):
                return (), False
            parameter = _parameter(name, value)
            parameters[name] = parameter
            complete &= parameter.type != "unknown"
    return tuple(parameters.values()), complete


def _literal_fqn(
    name: str | None,
    namespace: str | None,
    remappings: tuple[tuple[str, str], ...],
) -> str | None:
    if (
        name
        and _NODE_NAME.fullmatch(name)
        and namespace is not None
        and (
            namespace == "/"
            or namespace.startswith("/")
            and _NAMESPACE.fullmatch(namespace)
        )
        and not any(
            source.rsplit(":", 1)[-1] in _IDENTITY_REMAP for source, _ in remappings
        )
    ):
        return f"{namespace.rstrip('/')}/{name}"
    return None


def _node(path: str, call: ast.Call, values: dict[str, ast.expr]) -> LaunchNode:
    keywords = {item.arg: _resolve(item.value, values) for item in call.keywords}
    unresolved = set()
    if call.args or None in keywords:
        unresolved.add("arguments")
    package, executable, name, namespace = (
        _string(keywords.get(key))
        for key in ("package", "executable", "name", "namespace")
    )
    for key, value in (
        ("package", package),
        ("executable", executable),
        ("name", name),
        ("namespace", namespace),
    ):
        if value is None and key in keywords:
            unresolved.add(key)
    remappings, remap_complete = _remaps(keywords.get("remappings"))
    if not remap_complete and "remappings" in keywords:
        unresolved.add("remappings")
    parameters, parameter_complete = _parameters(keywords.get("parameters"))
    if not parameter_complete and "parameters" in keywords:
        unresolved.add("parameters")
    fqn = None
    if not ({"arguments", "namespace", "name", "remappings"} & unresolved) and not (
        {"arguments", "ros_arguments"} & keywords.keys()
    ):
        fqn = _literal_fqn(name, namespace, remappings)
    return LaunchNode(
        path,
        call.lineno,
        call.col_offset + 1,
        package,
        executable,
        name,
        namespace,
        fqn,
        "condition" in keywords,
        remappings,
        parameters,
        tuple(sorted(unresolved)),
    )


def _frontend_literal(value: str | None) -> str | None:
    if (
        value
        and len(value) <= 256
        and value.isprintable()
        and value == value.strip()
        and "$(" not in value
    ):
        return value
    return None


def _frontend_parameter(item: LaunchTag) -> LaunchParameter | None:
    attributes = item.attributes
    name = _frontend_literal(attributes.get("name"))
    value = _frontend_literal(attributes.get("value"))
    if (
        name is None
        or value is None
        or item.children
        or attributes.keys()
        - {
            "name",
            "value",
            "type",
        }
    ):
        return None
    kind = attributes.get("type")
    if kind == "str":
        return LaunchParameter(name, "string", None)
    try:
        literal = yaml.safe_load(value)
    except (yaml.YAMLError, RecursionError, ValueError):
        return None
    expected = {"bool": bool, "int": int, "float": float}
    if kind is not None and expected.get(kind) is not type(literal):
        return None
    if isinstance(literal, list):
        return LaunchParameter(name, "array", None)
    parameter = _parameter(name, ast.Constant(literal))
    return parameter if parameter.type != "unknown" else None


def _frontend_node(path: str, tag: LaunchTag) -> LaunchNode:
    attributes = tag.attributes
    values = {
        field: _frontend_literal(attributes.get(attribute))
        for attribute, field in _FRONTEND_NODE_FIELDS.items()
    }
    unresolved = {
        field
        for attribute, field in _FRONTEND_NODE_FIELDS.items()
        if attribute in attributes and values[field] is None
    }
    if {"args", "ros_args"} & attributes.keys():
        unresolved.add("arguments")
    if (
        attributes.keys()
        - _FRONTEND_NODE_FIELDS.keys()
        - {"if", "unless", "args", "ros_args", "exec_name", "output", "emulate_tty"}
    ):
        unresolved.add("attributes")
    remappings = []
    parameters: dict[str, LaunchParameter] = {}
    for child in tag.children:
        if child.name == "remap":
            source = _frontend_literal(child.attributes.get("from"))
            target = _frontend_literal(child.attributes.get("to"))
            if (
                source
                and target
                and not child.children
                and set(child.attributes) == {"from", "to"}
            ):
                remappings.append((source, target))
            else:
                unresolved.add("remappings")
        elif child.name == "param":
            parameter = _frontend_parameter(child)
            if parameter is None or parameter.name in parameters:
                unresolved.add("parameters")
            else:
                parameters[parameter.name] = parameter
        else:
            unresolved.add("actions")
    fqn = None
    package, executable = values["package"], values["executable"]
    if (
        package
        and PACKAGE_NAME.fullmatch(package)
        and executable
        and _EXECUTABLE.fullmatch(executable)
        and not unresolved & _FRONTEND_IDENTITY_FIELDS
    ):
        fqn = _literal_fqn(values["name"], values["namespace"], tuple(remappings))
    return LaunchNode(
        path,
        tag.line,
        tag.col,
        package,
        executable,
        values["name"],
        values["namespace"],
        fqn,
        "if" in attributes or "unless" in attributes,
        tuple(remappings),
        tuple(parameters.values()),
        tuple(sorted(unresolved)),
    )


def parameter_file_targets(
    path: str, module: ast.Module
) -> tuple[tuple[str, str, str, str], ...]:
    """Resolve package, executable, node name and config filename for direct actions."""
    bindings = PythonBindings(module)
    result = _action_sequence(module, bindings)
    if result is None:
        return ()
    actions, values = result
    targets = []
    for returned in actions:
        call = _resolve(returned, values)
        if not isinstance(call, ast.Call):
            return ()
        action = bindings.qualified(call.func)
        if action == _ARGUMENT:
            continue
        if action not in _LAUNCH_NODES:
            return ()
        if {item.arg for item in call.keywords} - _PARAMETER_TARGET_ARGUMENTS:
            continue
        node = _node(path, call, values)
        if (
            node.fqn is None
            or node.conditional
            or not node.package
            or not node.executable
        ):
            continue
        parameters = _resolve(
            next(
                (item.value for item in call.keywords if item.arg == "parameters"), None
            ),
            values,
        )
        if not isinstance(parameters, (ast.List, ast.Tuple)):
            continue
        for item in parameters.elts:
            expression = _resolve(item, values)
            resource = (
                _parameter_filename(expression, bindings, node.package)
                if expression
                else None
            )
            if resource is not None:
                targets.append((node.package, node.executable, node.fqn, resource[0]))
    return tuple(dict.fromkeys(targets))


def extract_launch_graph(workspace: WorkspaceScan) -> LaunchGraph:
    """Return statically reachable node declarations and unresolved launch files."""
    nodes = []
    issues = []
    for file in workspace.files:
        if file.kind != "launch" or not file.path.endswith(
            (".py", ".xml", ".yaml", ".yml")
        ):
            continue
        if not file.path.endswith(".py"):
            xml = file.path.endswith(".xml")
            format_name = "XML" if xml else "YAML"
            try:
                content = read_workspace_file(
                    workspace.root, file.path, MAX_LAUNCH_BYTES
                )
                tags = read_frontend_launch(content, xml=xml)
            except (
                OSError,
                ValueError,
                RecursionError,
                expat.ExpatError,
                yaml.YAMLError,
            ):
                issues.append(
                    LaunchIssue(
                        file.path,
                        f"Could not read a supported {format_name} launch file.",
                    )
                )
                continue
            for tag in tags:
                if tag.name == "node":
                    nodes.append(_frontend_node(file.path, tag))
                elif tag.name != "arg":
                    issues.append(
                        LaunchIssue(
                            file.path,
                            f"A {format_name} action requires dynamic evaluation.",
                        )
                    )
            continue
        try:
            content = read_workspace_file(workspace.root, file.path, MAX_LAUNCH_BYTES)
            module = ast.parse(content.decode("utf-8-sig"))
        except (OSError, SyntaxError, ValueError, RecursionError):
            issues.append(
                LaunchIssue(file.path, "Could not read a valid Python launch file.")
            )
            continue
        bindings = PythonBindings(module)
        result = _action_sequence(module, bindings)
        if result is None:
            issues.append(
                LaunchIssue(
                    file.path, "The launch description requires dynamic evaluation."
                )
            )
            continue
        actions, values = result
        for action in actions:
            declared = _resolve(action, values)
            target = (
                bindings.qualified(declared.func)
                if isinstance(declared, ast.Call)
                else ""
            )
            if isinstance(declared, ast.Call) and target in _LAUNCH_NODES:
                nodes.append(_node(file.path, declared, values))
            elif target != _ARGUMENT:
                issues.append(
                    LaunchIssue(
                        file.path,
                        "A returned action could not be resolved as a static node.",
                    )
                )
    return LaunchGraph(tuple(nodes), tuple(dict.fromkeys(issues)))
