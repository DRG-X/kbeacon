"""Locate the reliability member of a literal, locally bound C++ subscription."""

from lens_core.models import CodeEntity
from tree_sitter import Language, Node, Parser
from tree_sitter_cpp import language as cpp_language

from ._cpp import _arguments, _direct_local_call, _literal, _local_node_calls, _terminal
from ._syntax import descendants, nonnegative_int, text
from .runtime_diff import StaticNode

_OTHER_POLICIES = {"transient_local", "durability_volatile", "keep_all"}
_EXECUTORS = {
    "rclcpp::executors::SingleThreadedExecutor",
    "rclcpp::executors::MultiThreadedExecutor",
}


def _reliability(profile: Node, source: bytes) -> Node | None:
    token = None
    while profile.type == "call_expression":
        function = profile.child_by_field_name("function")
        if function is None:
            return None
        if text(function, source) in {"rclcpp::QoS", "::rclcpp::QoS"}:
            args = _arguments(profile)
            if (
                len(args) == 1
                and args[0].type == "number_literal"
                and nonnegative_int(text(args[0], source))
            ):
                return token
            return None
        operator = function.child_by_field_name("operator")
        policy = function.child_by_field_name("field")
        receiver = function.child_by_field_name("argument")
        if (
            function.type != "field_expression"
            or operator is None
            or operator.type != "."
            or policy is None
            or policy.type != "field_identifier"
            or receiver is None
            or _arguments(profile)
        ):
            return None
        method = text(policy, source)
        if method == "reliable" and token is None:
            token = policy
        elif method not in _OTHER_POLICIES:
            return None
        profile = receiver
    return None


def _executor_registration(reference: Node, body: Node, source: bytes) -> bool:
    args = reference.parent
    call = args.parent if args is not None else None
    if (
        call is None
        or call.type != "call_expression"
        or _arguments(call) != [reference]
        or call.parent is None
        or call.parent.type != "expression_statement"
        or call.parent.parent != body
    ):
        return False
    callee = call.child_by_field_name("function")
    if callee is None or callee.type != "field_expression":
        return False
    executor = callee.child_by_field_name("argument")
    operator = callee.child_by_field_name("operator")
    if (
        executor is None
        or executor.type != "identifier"
        or operator is None
        or operator.type != "."
        or text(callee.child_by_field_name("field"), source) != "add_node"
    ):
        return False
    name = text(executor, source)
    return any(
        statement.type == "declaration"
        and text(statement.child_by_field_name("type"), source) in _EXECUTORS
        and len(declarators := statement.children_by_field_name("declarator")) == 1
        and declarators[0].type == "identifier"
        and text(declarators[0], source) == name
        for statement in body.named_children
        if statement.start_byte < call.start_byte
    )


def _unaliased(constructor: Node, source: bytes) -> bool:
    declaration = constructor.parent
    statement = declaration.parent if declaration is not None else None
    body = statement.parent if statement is not None else None
    if declaration is None or body is None:
        return False
    binding = declaration.child_by_field_name("declarator")
    variable = text(binding, source)
    for reference in descendants(body):
        if (
            reference.type != "identifier"
            or reference == binding
            or text(reference, source) != variable
        ):
            continue
        use = _direct_local_call(reference, body)
        if use is not None and text(
            _terminal(use.child_by_field_name("function")), source
        ) in {"create_subscription", "create_publisher", "create_wall_timer"}:
            continue
        if not _executor_registration(reference, body, source):
            return False
    return True


def reliability_token(
    source: bytes, source_node: StaticNode, site: CodeEntity, fqn: str
) -> Node | None:
    """Find one token at an indexed source site without interpreting C++ macros."""
    root = Parser(Language(cpp_language())).parse(source).root_node
    if root.has_error or any(
        (item.type.startswith("preproc_") and item.type != "preproc_include")
        or item.type == "namespace_alias_definition"
        for item in descendants(root)
    ):
        return None
    for call, constructor in _local_node_calls(root, source).items():
        if (call.start_point.row + 1, call.start_point.column + 1) != (
            site.line,
            site.col,
        ):
            continue
        if (constructor.start_point.row + 1, constructor.start_point.column + 1) != (
            source_node.line,
            source_node.col,
        ):
            return None
        (node_name,) = _arguments(constructor)
        if f"/{_literal(node_name, source)}" != fqn or not _unaliased(
            constructor, source
        ):
            return None
        arguments = _arguments(call)
        if len(arguments) != 3 or _literal(arguments[0], source) != site.resolved_name:
            return None
        return _reliability(arguments[1], source)
    return None
