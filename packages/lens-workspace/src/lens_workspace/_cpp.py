from collections import Counter
from collections.abc import Iterator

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

_NODE_TYPES = {"rclcpp::Node", "rclcpp_lifecycle::LifecycleNode"}
_NODE_FACTORIES = {f"{kind}::make_shared" for kind in _NODE_TYPES}
_INTERFACES = {
    "create_publisher": "publisher",
    "create_subscription": "subscriber",
    "create_service": "service",
    "create_client": "client",
}
_CALLS = {
    "create_wall_timer": "timer",
    "create_timer": "timer",
    "declare_parameter": "parameter",
    "get_parameter": "parameter",
    "lookupTransform": "tf_lookup",
    "create_callback_group": "callback_group",
}
_CONSTRUCTORS = {
    "TransformBroadcaster": "tf_broadcaster",
    "StaticTransformBroadcaster": "tf_broadcaster",
    "TransformListener": "tf_listener",
    "Buffer": "tf_buffer",
    "SingleThreadedExecutor": "executor",
    "MultiThreadedExecutor": "executor",
}


def _terminal(node: Node | None) -> Node | None:
    while node is not None:
        field = {
            "field_expression": "field",
            "qualified_identifier": "name",
            "template_function": "name",
            "template_method": "name",
            "template_type": "name",
            "function_declarator": "declarator",
            "init_declarator": "declarator",
            "array_declarator": "declarator",
            "reference_declarator": "declarator",
            "pointer_declarator": "declarator",
        }.get(node.type)
        if field is None:
            return node
        node = node.child_by_field_name(field)
    return None


def _template_argument(function: Node, source: bytes) -> str | None:
    while function.type in {"field_expression", "qualified_identifier"}:
        field = "field" if function.type == "field_expression" else "name"
        child = function.child_by_field_name(field)
        if child is None:
            return None
        function = child
    arguments = function.child_by_field_name("arguments")
    if (
        function.type not in {"template_method", "template_function", "template_type"}
        or arguments is None
    ):
        return None
    first = next(
        (child for child in arguments.named_children if child.type != "comment"), None
    )
    return text(first, source) or None


def _message_type(value: str | None) -> str | None:
    if value is None:
        return None
    parts = value.removeprefix("::").split("::")
    if len(parts) == 3 and parts[1] in {"msg", "srv", "action"}:
        return "/".join(parts)
    return value


def _literal(node: Node, source: bytes) -> str | None:
    if node.type != "string_literal":
        return None
    raw = text(node, source)
    if len(raw) > 16384 or "\\" in raw:
        return None
    prefix, opening, value = raw.partition('"')
    if opening and prefix in {"", "u8", "u", "U", "L"} and value.endswith('"'):
        return value[:-1]
    return None


def _constant_values(root: Node, source: bytes) -> dict[str, str]:
    names: Counter[str] = Counter()
    for node in descendants(root):
        for declarator in node.children_by_field_name("declarator"):
            if node.type in {
                "declaration",
                "field_declaration",
                "parameter_declaration",
            }:
                names[text(_terminal(declarator), source)] += 1
        if node.type in {"preproc_def", "preproc_function_def"}:
            names[text(node.child_by_field_name("name"), source)] += 1

    values: dict[str, str] = {}
    for declaration in root.named_children:
        if declaration.type != "declaration" or not any(
            child.type == "type_qualifier" and text(child, source) == "constexpr"
            for child in declaration.named_children
        ):
            continue
        for declarator in declaration.children_by_field_name("declarator"):
            name = text(_terminal(declarator), source)
            value = declarator.child_by_field_name("value")
            if value is not None and names[name] == 1:
                literal = _literal(value, source)
                if literal is not None:
                    values[name] = literal
    return values


def _resolved_name(node: Node, source: bytes, constants: dict[str, str]) -> str | None:
    if node.type == "identifier":
        return constants.get(text(node, source))
    if node.type == "concatenated_string":
        parts = [
            _literal(child, source)
            for child in node.named_children
            if child.type != "comment"
        ]
        if all(part is not None for part in parts):
            return "".join(part for part in parts if part is not None)
        return None
    return _literal(node, source)


def _arguments(node: Node) -> list[Node]:
    arguments = node.child_by_field_name("arguments") or next(
        (child for child in node.named_children if child.type == "argument_list"), None
    )
    return (
        [child for child in arguments.named_children if child.type != "comment"]
        if arguments
        else []
    )


def _scope(node: Node, source: bytes) -> str:
    names: list[str] = []
    parent = node.parent
    while parent is not None:
        if parent.type in {
            "class_specifier",
            "struct_specifier",
            "namespace_definition",
        }:
            names.append(text(parent.child_by_field_name("name"), source))
        if parent.type == "function_definition":
            names.append(
                text(_terminal(parent.child_by_field_name("declarator")), source)
            )
        parent = parent.parent
    return ".".join(name for name in reversed(names) if name)


def _qos(node: Node, source: bytes) -> QoS | None:
    if node.type == "number_literal":
        depth = nonnegative_int(text(node, source))
        return QoS(depth=depth, history="keep_last") if depth is not None else None
    operations: list[str] = []
    while node.type == "call_expression":
        function = node.child_by_field_name("function")
        if function is None:
            return None
        name = text(_terminal(function), source)
        if function.type != "field_expression":
            break
        operations.append(name)
        receiver = function.child_by_field_name("argument")
        if receiver is None:
            return None
        node = receiver
    else:
        return None

    if name == "SensorDataQoS":
        result = sensor_qos()
    elif name == "QoS":
        args = _arguments(node)
        depth = nonnegative_int(text(args[0], source)) if args else None
        result = QoS(
            depth=depth, history="keep_last" if depth is not None else "unknown"
        )
    else:
        return None
    for operation in reversed(operations):
        if operation in {"reliable", "best_effort"}:
            result.reliability = (
                "reliable" if operation == "reliable" else "best_effort"
            )
        if operation in {"transient_local", "durability_volatile"}:
            result.durability = (
                "transient_local" if operation == "transient_local" else "volatile"
            )
        if operation == "keep_all":
            result.history, result.depth = "keep_all", None
    return result


def _direct_bases(node: Node, source: bytes) -> tuple[str, ...]:
    bases = next(
        (child for child in node.named_children if child.type == "base_class_clause"),
        None,
    )
    return (
        tuple(
            text(base, source).removeprefix("::")
            for base in bases.named_children
            if base.type not in {"access_specifier", "comment"}
        )
        if bases is not None
        else ()
    )


def _is_node_class(node: Node, source: bytes) -> bool:
    return not _NODE_TYPES.isdisjoint(_direct_bases(node, source))


def _unqualified_node_base(node: Node, name: str, source: bytes) -> bool:
    if node.type != "field_initializer" or name not in {"Node", "LifecycleNode"}:
        return False
    initializers = node.parent
    constructor = initializers.parent if initializers is not None else None
    body = constructor.parent if constructor is not None else None
    if body is None or body.type != "field_declaration_list":
        return False
    owner = body.parent
    if owner is None or owner.type not in {"class_specifier", "struct_specifier"}:
        return False
    if name == text(owner.child_by_field_name("name"), source):
        return False  # A same-name initializer can delegate to this constructor.
    bases = _direct_bases(owner, source)
    if len(bases) != 1 or bases[0] not in _NODE_TYPES:
        return False
    if bases[0].rsplit("::", 1)[-1] != name:
        return False
    for member in body.named_children:
        if member.type.startswith("preproc_"):
            return False
        declarations = list(member.children_by_field_name("declarator"))
        declared_type = member.child_by_field_name("type")
        if declared_type is not None:
            type_name = declared_type.child_by_field_name("name")
            if type_name is not None:
                declarations.append(type_name)
        member_name = member.child_by_field_name("name")
        if member_name is not None:
            declarations.append(member_name)
        if member.type == "using_declaration":
            declarations.extend(member.named_children)
        if any(
            text(_terminal(declaration), source) == name for declaration in declarations
        ):
            return False
    return True


def _call_entity(
    node: Node, source: bytes, file: str, constants: dict[str, str]
) -> CodeEntity | None:
    function = node.child_by_field_name("function")
    if function is None and node.type == "field_initializer":
        function = node.named_child(0)
    if function is None:
        return None

    name = text(_terminal(function), source)
    callee = text(function, source).removeprefix("::")
    msg_type = None
    qos = None
    index = 0
    arguments = _arguments(node)
    if name in _CONSTRUCTORS:
        return entity(
            _CONSTRUCTORS[name],
            node,
            file,
            _scope(node, source),
            callee,
            name,
            confidence=0.85,
        )
    if callee == "RCLCPP_COMPONENTS_REGISTER_NODE" and len(arguments) == 1:
        component = text(arguments[0], source)
        return entity(
            "component",
            node,
            file,
            _scope(node, source),
            component,
            component,
            confidence=0.9,
        )
    if (
        callee in _NODE_TYPES
        or callee in _NODE_FACTORIES
        or (
            name == "make_shared"
            and _template_argument(function, source) in _NODE_TYPES
        )
        or _unqualified_node_base(node, callee, source)
    ):
        kind = "node"
    elif name in {"create_server", "create_client"} and callee.startswith(
        "rclcpp_action::"
    ):
        kind = "action_server" if name == "create_server" else "action_client"
        index = 1
        msg_type = _message_type(_template_argument(function, source))
    elif name in _INTERFACES:
        kind = _INTERFACES[name]
        msg_type = _message_type(_template_argument(function, source))
        if name in {"create_publisher", "create_subscription"} and len(arguments) > 1:
            qos = _qos(arguments[1], source)
    elif name in _CALLS:
        kind = _CALLS[name]
    else:
        return None

    if index >= len(arguments):
        return None
    argument = arguments[index]
    expression = text(argument, source)
    resolved = _resolved_name(argument, source, constants)
    if kind == "node" and resolved is not None and len(arguments) > 1:
        namespace = _resolved_name(arguments[1], source, constants)
        if namespace is not None:
            resolved = qualify_node_name(resolved, namespace)
    return entity(
        kind,
        node,
        file,
        _scope(node, source),
        expression,
        resolved,
        confidence=0.9 if resolved is not None else 0.55,
        msg_type=msg_type,
        qos=qos,
    )


def _constructed_declarations(
    node: Node, source: bytes, file: str, constants: dict[str, str]
) -> Iterator[CodeEntity]:
    type_node = node.child_by_field_name("type")
    type_name = text(_terminal(type_node), source)
    kind = _CONSTRUCTORS.get(type_name)
    if (
        type_node is not None
        and type_name == "Subscriber"
        and text(type_node.child_by_field_name("scope"), source) == "message_filters"
    ):
        enclosing = _scope(node, source)
        msg_type = _message_type(_template_argument(type_node, source))
        for declarator in node.children_by_field_name("declarator"):
            arguments = _arguments(declarator)
            if len(arguments) < 2:
                continue
            topic = arguments[1]
            resolved = _resolved_name(topic, source, constants)
            qos = (
                sensor_qos()
                if len(arguments) > 2
                and text(arguments[2], source) == "rmw_qos_profile_sensor_data"
                else None
            )
            yield entity(
                "subscriber",
                declarator,
                file,
                enclosing,
                text(topic, source),
                resolved,
                confidence=0.9 if resolved is not None else 0.55,
                msg_type=msg_type,
                qos=qos,
            )
        return
    if kind is None:
        return
    enclosing = _scope(node, source)
    for declarator in node.children_by_field_name("declarator"):
        name = text(_terminal(declarator), source)
        if name:
            yield entity(kind, declarator, file, enclosing, name, name, confidence=0.85)


def _direct_owner(node: Node, source: bytes, kind: str) -> str | None:
    if kind == "node" and node.type != "field_initializer":
        return None
    if kind in {"publisher", "subscriber"}:
        callee = node.child_by_field_name("function")
        if callee is None:
            return None
        if callee.type == "field_expression":
            if text(callee.child_by_field_name("argument"), source) != "this":
                return None
        elif callee.type not in {"template_function", "identifier"}:
            return None
    elif kind != "node":
        return None

    current = node.parent
    while current is not None and current.type not in {
        "class_specifier",
        "struct_specifier",
    }:
        current = current.parent
    if current is None or not _is_node_class(current, source):
        return None
    scope = _scope(current, source)
    name = text(current.child_by_field_name("name"), source)
    return f"{scope}.{name}" if scope else name


def _local_node_definition(statement: Node, source: bytes) -> tuple[Node, Node] | None:
    if (
        statement.type != "declaration"
        or text(statement.child_by_field_name("type"), source) != "auto"
    ):
        return None
    declarators = statement.children_by_field_name("declarator")
    if len(declarators) != 1 or declarators[0].type != "init_declarator":
        return None
    variable = declarators[0].child_by_field_name("declarator")
    constructor = declarators[0].child_by_field_name("value")
    if (
        variable is None
        or variable.type != "identifier"
        or constructor is None
        or constructor.type != "call_expression"
    ):
        return None
    callee = constructor.child_by_field_name("function")
    if callee is None or callee.type != "qualified_identifier":
        return None
    if text(callee, source).removeprefix("::") not in _NODE_FACTORIES and (
        text(callee.child_by_field_name("scope"), source) != "std"
        or text(_terminal(callee), source) != "make_shared"
        or _template_argument(callee, source) != "rclcpp::Node"
    ):
        return None
    arguments = _arguments(constructor)
    if len(arguments) == 1 and _literal(arguments[0], source):
        return variable, constructor
    return None


def _direct_local_call(receiver: Node, body: Node) -> Node | None:
    callee = receiver.parent
    if (
        callee is None
        or callee.type != "field_expression"
        or callee.child_by_field_name("argument") != receiver
        or (operator := callee.child_by_field_name("operator")) is None
        or operator.type != "->"
    ):
        return None
    call = callee.parent
    if (
        call is None
        or call.type != "call_expression"
        or call.child_by_field_name("function") != callee
        or call.parent is None
    ):
        return None
    statement = call.parent
    if statement.type == "init_declarator":
        if statement.child_by_field_name("value") != call or statement.parent is None:
            return None
        statement = statement.parent
    if (
        statement.type in {"declaration", "expression_statement"}
        and statement.parent == body
    ):
        return call
    return None


def _local_node_calls(root: Node, source: bytes) -> dict[Node, Node]:
    """Bind direct calls to uniquely declared, unaliased local ROS node receivers."""
    calls: dict[Node, Node] = {}
    for function in root.named_children:
        body = function.child_by_field_name("body")
        if function.type != "function_definition" or body is None:
            continue
        bindings = dict(
            definition
            for statement in body.named_children
            if (definition := _local_node_definition(statement, source)) is not None
        )
        if not bindings:
            continue
        counts = Counter(text(variable, source) for variable in bindings)
        active: dict[str, Node] = {}
        for identifier in descendants(body):
            if identifier.type != "identifier":
                continue
            name = text(identifier, source)
            if identifier in bindings and counts[name] == 1:
                active[name] = bindings[identifier]
            elif name in active:
                call = _direct_local_call(identifier, body)
                if call is None:
                    # Assignment, aliasing, shadowing or an escape invalidates later uses.
                    active.pop(name)
                else:
                    calls[call] = active[name]
    return calls


def extract(
    root: Node, source: bytes, file: str
) -> Iterator[tuple[CodeEntity, str | None]]:
    constants = _constant_values(root, source)
    local_calls = _local_node_calls(root, source)
    local_nodes = set(local_calls.values())
    for node in descendants(root):
        if node.type in {"class_specifier", "struct_specifier"} and _is_node_class(
            node, source
        ):
            name = text(node.child_by_field_name("name"), source)
            yield (
                entity(
                    "node_class",
                    node,
                    file,
                    _scope(node, source),
                    name,
                    name,
                    confidence=0.9,
                ),
                None,
            )
        if node.type in {"call_expression", "field_initializer"} and not node.has_error:
            item = _call_entity(node, source, file, constants)
            if item is not None:
                local = local_calls.get(node)
                if item.kind == "node" and node in local_nodes:
                    local = node
                owner = (
                    f"local@{local.start_byte}"
                    if local is not None
                    and item.kind in {"node", "publisher", "subscriber"}
                    else _direct_owner(node, source, item.kind)
                )
                yield item, owner
        if node.type in {"declaration", "field_declaration"} and not node.has_error:
            yield from (
                (item, None)
                for item in _constructed_declarations(node, source, file, constants)
            )
