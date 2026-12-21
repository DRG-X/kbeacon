import ast
import math
from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import dataclass

from lens_core.models import CodeEntity, QoS
from tree_sitter import Node

from ._syntax import (
    descendants,
    entity,
    nonnegative_int,
    qualify_node_name,
    sensor_qos,
    text,
)


@dataclass(frozen=True)
class _Call:
    kind: str
    name_keyword: str | None = None
    name_index: int = 0
    type_keyword: str | None = None
    type_index: int = 0
    qos_index: int | None = None


_CALLS = {
    "Node": _Call("node", "node_name"),
    "LifecycleNode": _Call("node", "node_name"),
    "create_node": _Call("node", "node_name"),
    "create_publisher": _Call("publisher", "topic", 1, "msg_type", 0, 2),
    "create_lifecycle_publisher": _Call("publisher", "topic", 1, "msg_type", 0, 2),
    "create_subscription": _Call("subscriber", "topic", 1, "msg_type", 0, 3),
    "Subscriber": _Call("subscriber", "topic", 2, "msg_type", 1),
    "create_service": _Call("service", "srv_name", 1, "srv_type"),
    "create_client": _Call("client", "srv_name", 1, "srv_type"),
    "ActionServer": _Call("action_server", "action_name", 2, "action_type", 1),
    "ActionClient": _Call("action_client", "action_name", 2, "action_type", 1),
    "create_timer": _Call("timer", "timer_period_sec"),
    "declare_parameter": _Call("parameter", "name"),
    "get_parameter": _Call("parameter", "name"),
    "lookup_transform": _Call("tf_lookup", "target_frame"),
}
_CONSTRUCTORS = {
    "TransformBroadcaster": "tf_broadcaster",
    "StaticTransformBroadcaster": "tf_broadcaster",
    "TransformListener": "tf_listener",
    "Buffer": "tf_buffer",
    "MutuallyExclusiveCallbackGroup": "callback_group",
    "ReentrantCallbackGroup": "callback_group",
    "SingleThreadedExecutor": "executor",
    "MultiThreadedExecutor": "executor",
}
_NODE_CLASSES = {"Node", "LifecycleNode"}
_ROS_NODE_FACTORIES = {
    "rclpy.create_node",
    "rclpy.node.Node",
    "rclpy.lifecycle.LifecycleNode",
    "rclpy.lifecycle.node.LifecycleNode",
}


def _literal_declarations(body: list[ast.stmt], writes: Counter[str]) -> dict[str, str]:
    constants: dict[str, str] = {}
    for statement in body:
        value: ast.expr | None
        if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
            target, value = statement.targets[0], statement.value
        elif isinstance(statement, ast.AnnAssign):
            target, value = statement.target, statement.value
        else:
            continue
        if (
            isinstance(target, ast.Name)
            and writes[target.id] == 1
            and isinstance(value, ast.Constant)
            and isinstance(value.value, str)
        ):
            constants[target.id] = value.value
    return constants


def _writes(nodes: Iterator[ast.AST]) -> Counter[str]:
    names: Counter[str] = Counter()
    for node in nodes:
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            names[node.id] += 1
        if isinstance(node, ast.arg):
            names[node.arg] += 1
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            names[node.name] += 1
        if (
            isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar))
            and node.name
        ):
            names[node.name] += 1
        if isinstance(node, ast.MatchMapping) and node.rest:
            names[node.rest] += 1
        if isinstance(node, ast.alias):
            names[node.asname or node.name.partition(".")[0]] += 1
    return names


class PythonBindings:
    def __init__(
        self, module: ast.Module, *, writes: Counter[str] | None = None
    ) -> None:
        if writes is None:
            writes = _writes(ast.walk(module))
        imports: dict[str, list[str]] = defaultdict(list)
        self.names = {
            name: f"builtins.{name}"
            for name in ("input", "open")
            if not writes[name] and not writes["*"]
        }
        for statement in module.body:
            if isinstance(statement, ast.Import):
                for alias in statement.names:
                    name = alias.asname or alias.name.partition(".")[0]
                    imports[name].append(alias.name if alias.asname else name)
            if (
                isinstance(statement, ast.ImportFrom)
                and statement.module
                and not statement.level
            ):
                for alias in statement.names:
                    name = alias.asname or alias.name
                    if name != "*":
                        imports[name].append(f"{statement.module}.{alias.name}")
        self.names.update(
            {
                name: targets[0]
                for name, targets in imports.items()
                if writes[name] == len(targets) and len(set(targets)) == 1
            }
        )

    def qualified(self, node: ast.AST | None) -> str:
        if isinstance(node, ast.Name):
            return self.names.get(node.id, "")
        if isinstance(node, ast.Attribute):
            parent = self.qualified(node.value)
            if parent:
                return f"{parent}.{node.attr}"
        return ""


def _local_node_owners(
    module: ast.Module, writes: Counter[str]
) -> dict[tuple[int, int], str]:
    """Associate direct endpoint calls with unaliased local ROS node variables."""
    if any(
        isinstance(statement, ast.ImportFrom)
        and any(alias.name == "*" for alias in statement.names)
        for statement in module.body
    ):
        return {}
    bindings = PythonBindings(module, writes=writes)
    if not any(
        name == "rclpy" or name.startswith("rclpy.") for name in bindings.names.values()
    ):
        return {}
    owners: dict[tuple[int, int], str] = {}
    for function in module.body:
        if not isinstance(function, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        local_writes = _writes(ast.walk(function))
        external = {
            name
            for item in ast.walk(function)
            if isinstance(item, (ast.Global, ast.Nonlocal))
            for name in item.names
        }
        active: dict[str, str] = {}
        for statement in function.body:
            target = None
            if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
                target, value = statement.targets[0], statement.value
            elif isinstance(statement, ast.AnnAssign):
                target, value = statement.target, statement.value
            elif isinstance(statement, ast.Expr):
                value = statement.value
            else:
                value = None
            call = value if isinstance(value, ast.Call) else None
            receiver: ast.expr | None = None
            if call is not None and isinstance(call.func, ast.Attribute):
                descriptor = _CALLS.get(call.func.attr)
                if descriptor is not None and descriptor.kind in {
                    "publisher",
                    "subscriber",
                }:
                    receiver = call.func.value
            if active:
                for child in ast.walk(statement):
                    if isinstance(child, ast.Name) and child is not receiver:
                        active.pop(child.id, None)
            if call is None:
                continue
            position = (call.lineno, call.col_offset)
            if (
                isinstance(target, ast.Name)
                and local_writes[target.id] == 1
                and target.id not in external
                and bindings.qualified(call.func) in _ROS_NODE_FACTORIES
            ):
                owner = f"local@{call.lineno}:{call.col_offset}"
                owners[position] = active[target.id] = owner
            elif isinstance(receiver, ast.Name) and receiver.id in active:
                owners[position] = active[receiver.id]
    return owners


@dataclass
class _Context:
    constants: dict[str, str]
    aliases: dict[str, str]
    class_constants: dict[tuple[int, int], dict[str, str]]
    local_owners: dict[tuple[int, int], str]

    @classmethod
    def from_source(cls, source: bytes) -> "_Context":
        try:
            module = ast.parse(source.decode("utf-8"))
        except (SyntaxError, ValueError, RecursionError):
            return cls({}, {}, {}, {})

        names = _writes(ast.walk(module))
        aliases: dict[str, str] = {}
        for statement in module.body:
            if (
                isinstance(statement, ast.ImportFrom)
                and not statement.level
                and statement.module
            ):
                for alias in statement.names:
                    key = alias.asname or alias.name
                    if names[key] == 1:
                        aliases[key] = f"{statement.module}.{alias.name}"
            if isinstance(statement, ast.Import):
                for alias in statement.names:
                    if alias.asname and names[alias.asname] == 1:
                        aliases[alias.asname] = alias.name

        class_constants: dict[tuple[int, int], dict[str, str]] = {}
        for node in ast.walk(module):
            if not isinstance(node, ast.ClassDef):
                continue
            constants = _literal_declarations(node.body, _writes(ast.walk(node)))
            for child in ast.walk(node):
                if isinstance(child, ast.Attribute) and isinstance(
                    child.ctx, (ast.Store, ast.Del)
                ):
                    constants.pop(child.attr, None)
            class_constants[(node.lineno - 1, node.col_offset)] = constants
        return cls(
            _literal_declarations(module.body, names),
            aliases,
            class_constants,
            _local_node_owners(module, names),
        )

    def qualified(self, name: str) -> str:
        head, dot, rest = name.partition(".")
        return self.aliases.get(head, head) + dot + rest


def _name(
    node: ast.AST, context: _Context, class_constants: dict[str, str]
) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        return context.constants.get(node.id)
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        if node.value.id == "self":
            return class_constants.get(node.attr)
    if isinstance(node, ast.JoinedStr):
        parts: list[str] = []
        for item in node.values:
            if (
                isinstance(item, ast.FormattedValue)
                and item.conversion == -1
                and item.format_spec is None
            ):
                item = item.value
            if isinstance(item, ast.JoinedStr):
                return None
            value = _name(item, context, class_constants)
            if value is None:
                return None
            parts.append(value)
        return "".join(parts)
    return None


def _resolve(
    expression: str,
    context: _Context,
    class_constants: dict[str, str],
    *,
    numeric: bool = False,
) -> str | None:
    if not expression or len(expression) > 16384:
        return None
    try:
        node = ast.parse(expression, mode="eval").body
    except (SyntaxError, ValueError, RecursionError):
        return None
    if numeric and isinstance(node, ast.Constant):
        value = node.value
        if type(value) is int and value >= 0:
            return expression
        if type(value) is float and math.isfinite(value) and value >= 0:
            return expression
    return _name(node, context, class_constants)


@dataclass
class _Arguments:
    positional: list[Node]
    keywords: dict[str, Node]

    @classmethod
    def from_call(cls, node: Node, source: bytes) -> "_Arguments":
        arguments = node.child_by_field_name("arguments")
        positional: list[Node] = []
        keywords: dict[str, Node] = {}
        spread = False
        for child in arguments.named_children if arguments else []:
            if child.type == "keyword_argument":
                value = child.child_by_field_name("value")
                if value is not None:
                    keywords[text(child.child_by_field_name("name"), source)] = value
            elif child.type == "list_splat":
                spread = True
            elif child.type not in {"dictionary_splat", "comment"} and not spread:
                positional.append(child)
        return cls(positional, keywords)

    def get(self, index: int, key: str | None = None) -> Node | None:
        if key is not None and key in self.keywords:
            return self.keywords[key]
        return self.positional[index] if index < len(self.positional) else None


def _qos(node: Node | None, source: bytes, context: _Context) -> QoS | None:
    if node is None:
        return None
    if node.type == "integer":
        depth = nonnegative_int(text(node, source))
        return QoS(depth=depth, history="keep_last") if depth is not None else None
    name = context.qualified(text(node, source)).rsplit(".", 1)[-1]
    if name == "qos_profile_sensor_data":
        return sensor_qos()
    if node.type != "call":
        return None
    function = context.qualified(text(node.child_by_field_name("function"), source))
    if function.rsplit(".", 1)[-1] != "QoSProfile":
        return None
    options = _Arguments.from_call(node, source).keywords
    depth = nonnegative_int(text(options.get("depth"), source))
    reliability = text(options.get("reliability"), source).rsplit(".", 1)[-1]
    durability = text(options.get("durability"), source).rsplit(".", 1)[-1]
    history = text(options.get("history"), source).rsplit(".", 1)[-1]
    qos = QoS(depth=depth)
    if reliability in {"RELIABLE", "BEST_EFFORT"}:
        qos.reliability = "reliable" if reliability == "RELIABLE" else "best_effort"
    if durability in {"TRANSIENT_LOCAL", "VOLATILE"}:
        qos.durability = (
            "transient_local" if durability == "TRANSIENT_LOCAL" else "volatile"
        )
    if history in {"KEEP_ALL", "KEEP_LAST"}:
        qos.history = "keep_all" if history == "KEEP_ALL" else "keep_last"
    return qos


def _is_node_class(node: Node, source: bytes, context: _Context) -> bool:
    bases = node.child_by_field_name("superclasses")
    return bases is not None and any(
        context.qualified(text(base, source)).rsplit(".", 1)[-1] in _NODE_CLASSES
        for base in bases.named_children
    )


def _scope(node: Node, source: bytes) -> tuple[str, Node | None]:
    names: list[str] = []
    nearest_class = None
    parent = node.parent
    while parent is not None:
        if parent.type in {"class_definition", "function_definition"}:
            names.append(text(parent.child_by_field_name("name"), source))
        if parent.type == "class_definition" and nearest_class is None:
            nearest_class = parent
        parent = parent.parent
    return ".".join(reversed(names)), nearest_class


def _message_type(node: Node | None, source: bytes, context: _Context) -> str | None:
    value = context.qualified(text(node, source))
    parts = value.split(".")
    if len(parts) == 3 and parts[1] in {"msg", "srv", "action"}:
        return "/".join(parts)
    return value or None


def _call_entity(
    node: Node, source: bytes, file: str, context: _Context
) -> tuple[CodeEntity, str | None] | None:
    function = node.child_by_field_name("function")
    if function is None:
        return None
    qualified = context.qualified(text(function, source))
    name = qualified.rsplit(".", 1)[-1]
    pattern = _CALLS.get(name)
    singleton_kind = _CONSTRUCTORS.get(name)
    super_init = name == "__init__" and qualified.startswith("super(")
    if not (pattern or singleton_kind or super_init):
        return None
    if name == "Subscriber" and not qualified.startswith("message_filters."):
        return None

    enclosing, class_node = _scope(node, source)
    if singleton_kind is not None:
        return (
            entity(
                singleton_kind, node, file, enclosing, qualified, name, confidence=0.85
            ),
            None,
        )
    if (
        super_init
        and class_node is not None
        and _is_node_class(class_node, source, context)
    ):
        pattern = _CALLS["Node"]
    if pattern is None:
        return None

    arguments = _Arguments.from_call(node, source)
    class_constants = {}
    if class_node is not None:
        point = class_node.start_point
        class_constants = context.class_constants.get((point.row, point.column), {})
    expression = text(arguments.get(pattern.name_index, pattern.name_keyword), source)
    if not expression:
        return None
    resolved = _resolve(
        expression, context, class_constants, numeric=pattern.kind == "timer"
    )
    if pattern.kind == "node" and resolved is not None:
        namespace = _resolve(
            text(arguments.keywords.get("namespace"), source), context, class_constants
        )
        if namespace is not None:
            resolved = qualify_node_name(resolved, namespace)
    msg_type = None
    if pattern.type_keyword is not None:
        msg_type = _message_type(
            arguments.get(pattern.type_index, pattern.type_keyword), source, context
        )
    qos = None
    if pattern.qos_index is not None:
        qos = _qos(arguments.get(pattern.qos_index, "qos_profile"), source, context)
    item = entity(
        pattern.kind,
        node,
        file,
        enclosing,
        expression,
        resolved,
        confidence=0.9 if resolved is not None else 0.55,
        msg_type=msg_type,
        qos=qos,
        callback_group=text(arguments.keywords.get("callback_group"), source) or None,
    )
    point = node.start_point
    owner = (
        context.local_owners.get((point.row + 1, point.column))
        if item.kind in {"node", "publisher", "subscriber"}
        else None
    )
    receiver = function.child_by_field_name("object")
    if (
        class_node is not None
        and (
            super_init
            or (
                item.kind in {"publisher", "subscriber"}
                and text(receiver, source) == "self"
            )
        )
        and _is_node_class(class_node, source, context)
    ):
        scope, _ = _scope(class_node, source)
        class_name = text(class_node.child_by_field_name("name"), source)
        owner = f"{scope}.{class_name}" if scope else class_name
    return item, owner


def extract(
    root: Node, source: bytes, file: str
) -> Iterator[tuple[CodeEntity, str | None]]:
    context = _Context.from_source(source)
    for node in descendants(root):
        if node.type == "class_definition" and _is_node_class(node, source, context):
            name = text(node.child_by_field_name("name"), source)
            enclosing, _ = _scope(node, source)
            yield (
                entity("node_class", node, file, enclosing, name, name, confidence=0.9),
                None,
            )
        if node.type == "call" and not node.has_error:
            item = _call_entity(node, source, file, context)
            if item is not None:
                yield item
