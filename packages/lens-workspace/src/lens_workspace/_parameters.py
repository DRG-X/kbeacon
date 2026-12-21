"""Compare explicit ROS Python declarations with confined YAML overrides."""

import ast
import math
import re
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml
from yaml.events import (
    AliasEvent,
    CollectionEndEvent,
    CollectionStartEvent,
    DocumentStartEvent,
)
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode

from ._paths import read_workspace_file
from ._python import PythonBindings, _writes
from .scanner import WorkspaceScan

_SEGMENT = r"[a-zA-Z_][a-zA-Z0-9_]*"
_NODE = re.compile(_SEGMENT)
_NAMESPACE = re.compile(rf"/{_SEGMENT}(?:/{_SEGMENT})*")
_PARAMETER = re.compile(rf"{_SEGMENT}(?:\.{_SEGMENT})*")
_INTEGER = re.compile(r"[+-]?(?:0|[1-9][0-9]{0,18})")
_DOUBLE = re.compile(r"[+-]?(?:0|[1-9][0-9]*)\.[0-9]+")
_TYPE_TAG = "tag:yaml.org,2002:"
_MAX_YAML_BYTES = 64 * 1024
_MAX_EVENTS = 8192
_ROS_NODE = "rclpy.node.Node"
_BUILTIN_PARAMETERS = frozenset({"use_sim_time", "start_type_description_service"})
NumericType = Literal["integer", "double"]
_EXPLICIT_NUMERIC: dict[str, NumericType] = {
    "rclpy.parameter.Parameter.Type.INTEGER": "integer",
    "rclpy.parameter.Parameter.Type.DOUBLE": "double",
}


@dataclass(frozen=True)
class _Declaration:
    type: NumericType
    path: str
    line: int


@dataclass(frozen=True)
class _NodeParameters:
    numeric: dict[str, _Declaration]
    complete_names: frozenset[str] | None = None


@dataclass(frozen=True)
class ParameterFinding:
    code: Literal["DEP-010", "DEP-011"]
    package_path: str
    path: str
    line: int
    col: int
    detail: str


def _string(node: ast.expr | None) -> str | None:
    return (
        node.value
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
        else None
    )


def _arguments(
    call: ast.Call, positional: tuple[str, ...]
) -> dict[str, ast.expr] | None:
    if len(call.args) > len(positional):
        return None
    arguments = dict(zip(positional, call.args))
    for keyword in call.keywords:
        if keyword.arg is None or keyword.arg in arguments:
            return None
        arguments[keyword.arg] = keyword.value
    return arguments


def _direct_call(statement: ast.stmt) -> ast.Call | None:
    if isinstance(statement, (ast.Expr, ast.Assign, ast.AnnAssign)):
        value = statement.value
        if (
            isinstance(value, ast.Attribute)
            and value.attr == "value"
            and isinstance(value.value, ast.Call)
            and isinstance(value.value.func, ast.Attribute)
            and value.value.func.attr == "declare_parameter"
        ):
            value = value.value
        if isinstance(value, ast.Call):
            return value
    return None


def _constructor(call: ast.Call) -> bool:
    function = call.func
    return (
        isinstance(function, ast.Attribute)
        and function.attr == "__init__"
        and isinstance(function.value, ast.Call)
        and isinstance(function.value.func, ast.Name)
        and function.value.func.id == "super"
        and not function.value.args
        and not function.value.keywords
    )


def _node_name(constructor: ast.Call) -> str | None:
    arguments = _arguments(constructor, ("node_name",))
    if arguments is None:
        return None
    name = _string(arguments.get("node_name"))
    namespace = _string(arguments["namespace"]) if "namespace" in arguments else ""
    if (
        name is None
        or not _NODE.fullmatch(name)
        or namespace is None
        or (namespace not in {"", "/"} and not _NAMESPACE.fullmatch(namespace))
    ):
        return None
    return f"{namespace.rstrip('/')}/{name}"


def _number_type(value: object) -> NumericType | None:
    if (
        isinstance(value, int)
        and not isinstance(value, bool)
        and -(1 << 63) <= value < 1 << 63
    ):
        return "integer"
    if isinstance(value, float) and math.isfinite(value):
        return "double"
    return None


def _python_type(node: ast.expr | None, bindings: PythonBindings) -> NumericType | None:
    if isinstance(node, ast.Attribute):
        return _EXPLICIT_NUMERIC.get(bindings.qualified(node))
    if isinstance(node, ast.Constant):
        return _number_type(node.value)
    if (
        isinstance(node, ast.UnaryOp)
        and isinstance(node.op, (ast.UAdd, ast.USub))
        and isinstance(node.operand, ast.Constant)
        and type(node.operand.value) in {int, float}
    ):
        return _number_type(ast.literal_eval(node))
    return None


def _literal_default(value: ast.expr | None, value_type: NumericType | None) -> bool:
    return value_type is not None or (
        isinstance(value, ast.Constant) and isinstance(value.value, (str, bool))
    )


def _literal_batch(
    call: ast.Call, bindings: PythonBindings
) -> tuple[tuple[str, ast.expr, int], ...] | None:
    arguments = _arguments(call, ("namespace", "parameters"))
    if arguments is None or arguments.keys() != {"namespace", "parameters"}:
        return None
    namespace = _string(arguments["namespace"])
    parameters = arguments["parameters"]
    if (
        namespace is None
        or (namespace and not _PARAMETER.fullmatch(namespace))
        or not isinstance(parameters, ast.List)
    ):
        return None
    prefix = f"{namespace}." if namespace else ""
    entries: list[tuple[str, ast.expr, int]] = []
    for item in parameters.elts:
        if not isinstance(item, ast.Tuple) or len(item.elts) != 2:
            return None
        key, default = item.elts
        name = _string(key)
        if (
            name is None
            or not _PARAMETER.fullmatch(name)
            or not _literal_default(default, _python_type(default, bindings))
        ):
            return None
        entries.append((prefix + name, default, item.lineno))
    return tuple(entries)


def _docstring(statement: ast.stmt) -> bool:
    return isinstance(statement, ast.Expr) and _string(statement.value) is not None


def _plain_assignment(statement: ast.stmt, receiver: str) -> bool:
    if not isinstance(statement, ast.Assign) or len(statement.targets) != 1:
        return False
    target = statement.targets[0]
    return (
        isinstance(target, ast.Attribute)
        and isinstance(target.value, ast.Name)
        and target.value.id == receiver
        and not target.attr.startswith("_")
    )


def _parameters(
    cls: ast.ClassDef,
    method: ast.FunctionDef,
    constructor: ast.Call,
    path: str,
    bindings: PythonBindings,
) -> _NodeParameters:
    positional = method.args.posonlyargs + method.args.args
    if not positional or _writes(ast.walk(method))[positional[0].arg] != 1:
        return _NodeParameters({})
    receiver = positional[0].arg
    direct = {
        item: stmt
        for stmt in method.body
        if (item := _direct_call(stmt)) is not None
        and (item.lineno, item.col_offset)
        > (constructor.lineno, constructor.col_offset)
    }
    if any(
        isinstance(item, ast.Attribute)
        and item.attr in {"declare_parameter", "declare_parameters"}
        and isinstance(item.ctx, (ast.Store, ast.Del))
        for item in ast.walk(cls)
    ):
        return _NodeParameters({})
    declarations: dict[str, _Declaration] = {}
    seen: set[str] = set()
    duplicates = False
    literal_statements: set[ast.stmt] = set()
    for call in ast.walk(cls):
        if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute):
            continue
        if call.func.attr not in {"declare_parameter", "declare_parameters"}:
            continue
        if not isinstance(call.func.value, ast.Name) or call.func.value.id != receiver:
            return _NodeParameters({})
        entries: tuple[tuple[str, ast.expr | None, int], ...]
        if call.func.attr == "declare_parameters":
            batch = _literal_batch(call, bindings)
            if batch is None:
                return _NodeParameters({})
            entries = batch
        else:
            name = (
                _string(call.args[0])
                if call.args
                else _string(
                    next((kw.value for kw in call.keywords if kw.arg == "name"), None)
                )
            )
            if name is None or not _PARAMETER.fullmatch(name):
                return _NodeParameters({})
            arguments = _arguments(call, ("name", "value"))
            default = (
                arguments["value"]
                if arguments is not None and arguments.keys() == {"name", "value"}
                else None
            )
            entries = ((name, default, call.lineno),)
        statement = direct.get(call)
        literal = statement is not None
        for name, default, line in entries:
            if name in seen:
                duplicates = True
                declarations.pop(name, None)
                continue
            seen.add(name)
            value_type = _python_type(default, bindings)
            if statement is not None and value_type is not None:
                declarations[name] = _Declaration(value_type, path, line)
            literal &= _literal_default(default, value_type)
        if (
            literal
            and statement is not None
            and (
                isinstance(statement, ast.Expr)
                or _plain_assignment(statement, receiver)
            )
        ):
            literal_statements.add(statement)
    closed = (
        len(positional) == 1
        and not method.args.kwonlyargs
        and method.args.vararg is None
        and method.args.kwarg is None
        and all(item is method or _docstring(item) for item in cls.body)
        and not duplicates
        and bool(seen)
        and all(
            stmt in literal_statements
            or isinstance(stmt, ast.Expr)
            and stmt.value is constructor
            or _docstring(stmt)
            for stmt in method.body
        )
    )
    return _NodeParameters(declarations, frozenset(seen) if closed else None)


def _python_nodes(
    module: ast.Module, path: str
) -> Iterator[tuple[str, _NodeParameters]]:
    bindings = PythonBindings(module)
    if _writes(ast.walk(module))["super"] or any(
        (isinstance(item, ast.alias) and item.name == "*")
        or (
            isinstance(item, ast.Attribute)
            and isinstance(item.ctx, (ast.Store, ast.Del))
            and any(
                target == bindings.qualified(item)
                or target.startswith(bindings.qualified(item) + ".")
                for target in (_ROS_NODE, *_EXPLICIT_NUMERIC)
            )
        )
        for item in ast.walk(module)
    ):
        return
    for cls in module.body:
        if not isinstance(cls, ast.ClassDef) or not any(
            bindings.qualified(base) == _ROS_NODE for base in cls.bases
        ):
            continue
        methods = [
            item
            for item in cls.body
            if isinstance(item, ast.FunctionDef) and item.name == "__init__"
        ]
        if len(methods) != 1:
            continue
        (method,) = methods
        constructors = [
            item
            for stmt in method.body
            if (item := _direct_call(stmt)) is not None and _constructor(item)
        ]
        if len(constructors) != 1 or (name := _node_name(constructors[0])) is None:
            continue
        if (
            cls.decorator_list
            or cls.keywords
            or len(cls.bases) != 1
            or method.decorator_list
            or {
                "declare_parameter",
                "declare_parameters",
                "__getattribute__",
                "__setattr__",
            }
            & _writes(ast.walk(cls)).keys()
            or {keyword.arg for keyword in constructors[0].keywords}
            - {"namespace", "node_name"}
        ):
            yield name, _NodeParameters({})
        else:
            yield name, _parameters(cls, method, constructors[0], path, bindings)


def _yaml_document(source: str) -> Node | None:
    depth = 0
    events = yaml.parse(source, Loader=yaml.SafeLoader)  # type: ignore[no-untyped-call]
    for count, event in enumerate(events, 1):
        if (
            count > _MAX_EVENTS
            or isinstance(event, AliasEvent)
            or getattr(event, "anchor", None) is not None
            or getattr(event, "tag", None) is not None
            or isinstance(event, DocumentStartEvent)
            and (event.version or event.tags)
        ):
            return None
        if isinstance(event, CollectionStartEvent):
            depth += 1
            if depth > 8:
                return None
        elif isinstance(event, CollectionEndEvent):
            depth -= 1
    document = yaml.compose(source, Loader=yaml.SafeLoader)  # type: ignore[no-untyped-call]
    return document if isinstance(document, Node) else None


def _mapping(node: Node | None) -> dict[str, tuple[ScalarNode, Node]] | None:
    if not isinstance(node, MappingNode) or node.tag != _TYPE_TAG + "map":
        return None
    values: dict[str, tuple[ScalarNode, Node]] = {}
    for key, value in node.value:
        if (
            not isinstance(key, ScalarNode)
            or key.tag != _TYPE_TAG + "str"
            or key.value in values
        ):
            return None
        values[key.value] = (key, value)
    return values


def _parameter_leaves(
    node: Node, prefix: str = ""
) -> dict[str, tuple[ScalarNode, Node]] | None:
    fields = _mapping(node)
    if fields is None:
        return None
    result: dict[str, tuple[ScalarNode, Node]] = {}
    for name, (key, value) in fields.items():
        qualified = prefix + name
        if isinstance(value, MappingNode):
            if not qualified.startswith("qos_overrides.") and not _PARAMETER.fullmatch(
                name
            ):
                return None
            group = _parameter_leaves(value, qualified + ".")
            if group is None or not result.keys().isdisjoint(group):
                return None
            result.update(group)
        elif qualified in result:
            return None
        elif isinstance(value, ScalarNode) or (
            isinstance(value, SequenceNode)
            and all(isinstance(item, ScalarNode) for item in value.value)
        ):
            result[qualified] = (key, value)
        else:
            return None
    return result


def _yaml_sections(
    document: Node | None,
) -> dict[str, dict[str, tuple[ScalarNode, Node]]]:
    sections = _mapping(document)
    if sections is None:
        return {}
    result: dict[str, dict[str, tuple[ScalarNode, Node]]] = {}
    for name, (_, section) in sections.items():
        qualified = f"/{name}" if _NODE.fullmatch(name) else name
        if not _NAMESPACE.fullmatch(qualified) or qualified in result:
            return {}
        fields = _mapping(section)
        if fields is None or fields.keys() != {"ros__parameters"}:
            return {}
        parameters = _parameter_leaves(fields["ros__parameters"][1])
        if parameters is None:
            return {}
        result[qualified] = parameters
    return result


def _yaml_type(node: Node) -> NumericType | None:
    if (
        not isinstance(node, ScalarNode)
        or node.style is not None
        or len(node.value) > 64
    ):
        return None
    if node.tag == _TYPE_TAG + "int" and _INTEGER.fullmatch(node.value):
        return _number_type(int(node.value, 10))
    if node.tag == _TYPE_TAG + "float" and _DOUBLE.fullmatch(node.value):
        return _number_type(float(node.value))
    return None


def check_launch_parameter_scope(
    root: Path, package: str, path: str, node: str
) -> ParameterFinding | None:
    try:
        source = read_workspace_file(root, path, _MAX_YAML_BYTES)
        document = _yaml_document(source.decode("utf-8-sig"))
    except (OSError, ValueError, RecursionError, yaml.YAMLError):
        return None
    sections = _yaml_sections(document)
    keys = _mapping(document)
    if keys is None or len(sections) != 1 or node in sections:
        return None
    configured, parameters = next(iter(sections.items()))
    if not parameters:
        return None
    key, _ = next(iter(keys.values()))
    return ParameterFinding(
        "DEP-010",
        package,
        path,
        key.start_mark.line + 1,
        key.start_mark.column + 1,
        f"Launch passes this parameter file to {node}, but its sole node section is {configured}.",
    )


class ParameterIndex:
    def __init__(self, workspace: WorkspaceScan) -> None:
        yaml_packages = {
            file.package_path
            for file in workspace.files
            if file.kind == "parameter_yaml_candidate"
        }
        names = Counter(package.name for package in workspace.packages)
        self._packages = {
            package.path
            for package in workspace.packages
            if package.build_type == "ament_python"
            and package.path in yaml_packages
            and names[package.name] == 1
        }
        self._nodes: dict[str, dict[str, _NodeParameters]] = {}
        self._incomplete: set[str] = set()

    def skip(self, package: str) -> None:
        self._incomplete.add(package)

    def record(self, package: str, path: str, module: ast.Module) -> None:
        if package not in self._packages:
            return
        for name, declarations in _python_nodes(module, path):
            nodes = self._nodes.setdefault(package, {})
            nodes[name] = _NodeParameters({}) if name in nodes else declarations

    def conflicts(self, workspace: WorkspaceScan) -> Iterator[ParameterFinding]:
        for file in workspace.files:
            package = file.package_path
            if (
                file.kind != "parameter_yaml_candidate"
                or package is None
                or package not in self._nodes
                or package in self._incomplete
            ):
                continue
            try:
                source = read_workspace_file(workspace.root, file.path, _MAX_YAML_BYTES)
                sections = _yaml_sections(_yaml_document(source.decode("utf-8-sig")))
            except (OSError, ValueError, RecursionError, yaml.YAMLError):
                continue
            for node, parameters in sections.items():
                declarations = self._nodes[package].get(node)
                if declarations is None:
                    continue
                for name, (key, value) in parameters.items():
                    if (
                        declarations.complete_names is not None
                        and name not in declarations.complete_names
                        and name not in _BUILTIN_PARAMETERS
                        and not name.startswith("qos_overrides.")
                        and _PARAMETER.fullmatch(name)
                    ):
                        yield ParameterFinding(
                            "DEP-010",
                            package,
                            file.path,
                            key.start_mark.line + 1,
                            key.start_mark.column + 1,
                            f"The node {node} does not declare YAML parameter {name!r} in its initializer.",
                        )
                    declared = declarations.numeric.get(name)
                    actual = _yaml_type(value)
                    if (
                        declared is not None
                        and actual is not None
                        and actual != declared.type
                    ):
                        yield ParameterFinding(
                            "DEP-011",
                            package,
                            file.path,
                            value.start_mark.line + 1,
                            value.start_mark.column + 1,
                            f"Parameter {name!r} for {node} is a YAML {actual}, while "
                            f"{declared.path}:{declared.line} declares {declared.type}.",
                        )
