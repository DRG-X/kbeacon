"""Inspect directly registered rclcpp callbacks without compiling a workspace."""

from collections import Counter, defaultdict
from collections.abc import Iterator

from tree_sitter import Node

from ._concurrency_types import ConcurrencyCode, ConcurrencyFinding, Group
from ._cpp import _arguments, _is_node_class, _template_argument, _terminal
from ._syntax import descendants, text

_CLASSES = {"class_specifier", "struct_specifier"}
_SCOPES = {*_CLASSES, "function_definition", "lambda_expression"}
_LOOPS = {"while_statement", "for_statement", "for_range_loop", "do_statement"}
_RESOURCES = {
    "create_publisher",
    "create_subscription",
    "create_timer",
    "create_wall_timer",
}
_REGISTRATION = {
    "create_wall_timer": (1, 2, True),
    "create_timer": (1, 2, True),
    "create_service": (1, 3, True),
    "create_subscription": (2, 3, False),
}
_DEFAULT: Group = ("default", "exclusive")
_EXECUTORS = {
    "rclcpp::executors::SingleThreadedExecutor": "single",
    "rclcpp::executors::MultiThreadedExecutor": "multi",
}
_SPIN = {"rclcpp::spin_some", "rclcpp::spin_until_future_complete", "rclcpp::spin_once"}
_BLOCKING = {
    "std::this_thread::sleep_for",
    "std::this_thread::sleep_until",
    "std::fopen",
    "std::getchar",
    "std::scanf",
    "cv::waitKey",
    "cv::waitKeyEx",
}
_LOCK_TYPES = {
    "std::lock_guard",
    "std::unique_lock",
    "std::scoped_lock",
    "std::shared_lock",
}


def _walk(body: Node | None) -> Iterator[tuple[Node, bool]]:
    pending = [(body, False)] if body is not None else []
    while pending:
        node, loop = pending.pop()
        if node.type in _SCOPES or node.type.startswith("preproc_"):
            continue
        yield node, loop
        pending.extend(
            (child, loop or node.type in _LOOPS)
            for child in reversed(node.named_children)
        )


def _arg(node: Node, index: int) -> Node | None:
    args = _arguments(node)
    return args[index] if index < len(args) else None


def _function(call: Node) -> Node | None:
    return (
        call.child_by_field_name("function") if call.type == "call_expression" else None
    )


def _name(node: Node | None, source: bytes) -> str:
    return text(_terminal(node), source)


def _receiver(function: Node | None) -> Node | None:
    if function is not None and function.type == "field_expression":
        return function.child_by_field_name("argument")
    return None


def _member(node: Node | None, source: bytes, *, explicit: bool = False) -> str:
    if node is None:
        return ""
    if node.type == "field_expression" and text(_receiver(node), source) == "this":
        return _name(node, source)
    return text(node, source) if not explicit and node.type == "identifier" else ""


def _node_call(call: Node, source: bytes) -> str:
    function = _function(call)
    if function is None:
        return ""
    if (
        function.type in {"identifier", "template_function"}
        or text(_receiver(function), source) == "this"
    ):
        return _name(function, source)
    return ""


def _qualified(node: Node | None, source: bytes) -> str:
    return text(node, source).removeprefix("::")


def _group(node: Node | None, groups: dict[str, Group], source: bytes) -> Group | None:
    if node is None or node.type == "null" or text(node, source) == "nullptr":
        return _DEFAULT
    return groups.get(_member(node, source))


def _modes(root: Node, owner: str, source: bytes) -> set[str]:
    """Find local node construction and executor bindings with matching variables."""
    modes: set[str] = set()

    def instance(expr: Node | None) -> bool:
        function = _function(expr) if expr is not None else None
        return (
            function is not None
            and _qualified(function, source).startswith("std::make_shared<")
            and _template_argument(function, source) == owner
        )

    for function in root.named_children:
        if function.type != "function_definition":
            continue
        body = function.child_by_field_name("body")
        if body is None:
            continue
        instances: set[str] = set()
        executors: dict[str, str] = {}
        for declaration in body.named_children:
            if declaration.type != "declaration":
                continue
            executor = _EXECUTORS.get(
                _qualified(declaration.child_by_field_name("type"), source)
            )
            for declarator in declaration.children_by_field_name("declarator"):
                value = declarator.child_by_field_name("value")
                name = _name(
                    declarator.child_by_field_name("declarator") or declarator, source
                )
                if instance(value):
                    instances.add(name)
                if executor == "single":
                    executors[name] = "single"
                if executor == "multi" and value is not None:
                    threads = (
                        value.named_child(1) if value.type == "argument_list" else None
                    )
                    count = text(threads, source)
                    if len(count) <= 9 and count.isdecimal() and int(count) >= 2:
                        executors[name] = "multi"
                    elif count == "1":
                        executors[name] = "single"
        enrolled: set[str] = set()
        spinning: set[str] = set()
        for call, _ in _walk(body):
            function_node = _function(call)
            if function_node is None:
                continue
            object_name = text(_receiver(function_node), source)
            target = _arg(call, 0)
            has_node = instance(target) or text(target, source) in instances
            if _qualified(function_node, source) == "rclcpp::spin" and has_node:
                modes.add("single")
            if object_name in executors:
                if _name(function_node, source) == "add_node" and has_node:
                    enrolled.add(object_name)
                if _name(function_node, source) == "spin":
                    spinning.add(object_name)
        modes.update(executors[name] for name in enrolled & spinning)
    return modes


def _member_state(
    constructor: Node | None, source: bytes
) -> tuple[dict[str, Group], dict[str, Group | None]]:
    assignments: dict[str, list[Node]] = defaultdict(list)
    groups: dict[str, Group] = {}
    clients: dict[str, Group | None] = {}
    if constructor is None:
        return groups, clients
    for statement in constructor.named_children:
        expr = (
            statement.named_child(0)
            if statement.type == "expression_statement"
            else None
        )
        if expr is None or expr.type != "assignment_expression":
            continue
        target = _member(expr.child_by_field_name("left"), source)
        rhs = expr.child_by_field_name("right")
        if target and rhs is not None:
            assignments[target].append(rhs)
    calls = {
        name: values[0] for name, values in assignments.items() if len(values) == 1
    }
    for name, expr in calls.items():
        if _node_call(expr, source) == "create_callback_group":
            value = _qualified(_arg(expr, 0), source)
            if value == "rclcpp::CallbackGroupType::MutuallyExclusive":
                groups[name] = (name, "exclusive")
            if value == "rclcpp::CallbackGroupType::Reentrant":
                groups[name] = (name, "reentrant")
    for name, expr in calls.items():
        if _node_call(expr, source) == "create_client":
            clients[name] = _group(_arg(expr, 2), groups, source)
    return groups, clients


def _callbacks(
    methods: dict[str, Node], owner: str, groups: dict[str, Group], source: bytes
) -> dict[tuple[str, Node], set[Group | None]]:
    uses: dict[tuple[str, Node], set[Group | None]] = defaultdict(set)
    for body in methods.values():
        for call, _ in _walk(body):
            method = _node_call(call, source)
            if method in methods or method not in _REGISTRATION:
                continue
            position, group_position, direct_group = _REGISTRATION[method]
            target = _arg(call, position)
            if target is None:
                continue
            group_expr = _arg(call, group_position)
            group = (
                _group(group_expr, groups, source)
                if direct_group or group_expr is None
                else None
            )
            if target.type == "lambda_expression":
                lambda_body = target.child_by_field_name("body")
                if lambda_body is not None:
                    uses[("<lambda>", lambda_body)].add(group)
            if _qualified(_function(target), source) == "std::bind":
                member = text(_arg(target, 0), source).removeprefix("&")
                prefix, _, name = member.rpartition("::")
                if (
                    prefix == owner
                    and name in methods
                    and text(_arg(target, 1), source) == "this"
                ):
                    uses[(name, methods[name])].add(group)
    return uses


def _future_origin(expr: Node | None, source: bytes) -> str:
    function = _function(expr) if expr is not None else None
    if _name(function, source) == "async_send_request":
        return _member(_receiver(function), source)
    return ""


def _local_names(nodes: list[tuple[Node, bool]], source: bytes) -> Counter[str]:
    names: Counter[str] = Counter()
    for node, _ in nodes:
        if node.type in {"declaration", "parameter_declaration"}:
            for declarator in node.children_by_field_name("declarator"):
                inner = declarator.child_by_field_name("declarator") or declarator
                names[_name(inner, source)] += 1
        if node.type == "assignment_expression":
            names[_member(node.child_by_field_name("left"), source)] += 1
    return names


def _callback_findings(
    name: str,
    nodes: list[tuple[Node, bool]],
    groups: set[Group | None],
    clients: dict[str, Group | None],
    single: bool,
    methods: dict[str, Node],
    source: bytes,
) -> Iterator[ConcurrencyFinding]:
    local_names = _local_names(nodes, source)
    futures = {
        _name(node.child_by_field_name("declarator"), source): _future_origin(
            node.child_by_field_name("value"), source
        )
        for node, _ in nodes
        if node.type == "init_declarator"
        and local_names[_name(node.child_by_field_name("declarator"), source)] == 1
    }
    polled = {
        _member(_receiver(_function(node)), source): node.start_byte
        for node, _ in reversed(nodes)
        if _name(_function(node), source) in {"wait_for", "wait_until"}
    }
    for call, loop in nodes:
        function = _function(call)
        if function is None:
            continue
        callee = _name(function, source)
        qualified = _qualified(function, source)
        receiver = _receiver(function)
        member = _member(receiver, source)
        if callee in {"get", "wait"}:
            client = futures.get(member, "") or _future_origin(receiver, source)
            if (
                client in clients
                and not local_names[client]
                and polled.get(member, call.start_byte) >= call.start_byte
            ):
                group = clients[client]
                if single or (
                    group is not None and group[1] == "exclusive" and group in groups
                ):
                    reason = (
                        "a single-threaded executor"
                        if single
                        else "a mutually exclusive group shared with the callback"
                    )
                    yield _finding(
                        "CONC-001",
                        f"Callback {name} waits for a service future on {reason}. "
                        "Use async_send_request() with a completion callback.",
                        call,
                    )
        if (
            qualified in _SPIN
            or callee == "wait_for_service"
            and loop
            and member in clients
            and not local_names[member]
        ):
            yield _finding(
                "CONC-002",
                f"Callback {name} calls {callee}() while its executor is running. "
                "Handle completion or service readiness asynchronously.",
                call,
            )
        if qualified in _BLOCKING:
            yield _finding(
                "CONC-003",
                f"Callback {name} invokes blocking operation {qualified}(). "
                "Move blocking work off the executor callback.",
                call,
            )
        if _node_call(call, source) in _RESOURCES and callee not in methods:
            yield _finding(
                "CONC-005",
                f"Callback {name} calls {callee}(), which can create a resource on every "
                "invocation. Initialize the resource once.",
                call,
            )


def _finding(code: ConcurrencyCode, detail: str, node: Node) -> ConcurrencyFinding:
    return ConcurrencyFinding(
        code, detail, node.start_point.row + 1, node.start_point.column + 1
    )


def check_cpp(root: Node, source: bytes) -> Iterator[ConcurrencyFinding]:
    for owner in descendants(root):
        if owner.type not in _CLASSES or not _is_node_class(owner, source):
            continue
        name = text(owner.child_by_field_name("name"), source)
        body = owner.child_by_field_name("body")
        if body is None:
            continue
        methods = {}
        atomic_fields: set[str] = set()
        for method in body.named_children:
            if method.type == "function_definition":
                method_name = _name(method.child_by_field_name("declarator"), source)
                method_body = method.child_by_field_name("body")
                if method_body is not None:
                    methods[method_name] = method_body
            if method.type == "field_declaration" and _qualified(
                method.child_by_field_name("type"), source
            ).partition("<")[0] in {"std::atomic", "std::atomic_flag"}:
                atomic_fields.update(
                    _name(field, source)
                    for field in method.children_by_field_name("declarator")
                )
        groups, clients = _member_state(methods.get(name), source)
        modes = _modes(root, name, source)
        reads: dict[str, dict[Group, str]] = defaultdict(dict)
        writes: dict[str, dict[Group, tuple[str, Node]]] = defaultdict(dict)
        for (callback, statement), uses in _callbacks(
            methods, name, groups, source
        ).items():
            nodes = list(_walk(statement))
            yield from _callback_findings(
                callback, nodes, uses, clients, "single" in modes, methods, source
            )
            if "multi" not in modes or len(uses) != 1:
                continue
            group = next(iter(uses))
            if group is None or any(_has_lock(node, source) for node, _ in nodes):
                continue
            for node, _ in nodes:
                member = _member(node, source, explicit=True)
                if not member or member in atomic_fields or node.parent is None:
                    continue
                parent = node.parent
                is_write = (
                    parent.type == "assignment_expression"
                    and parent.child_by_field_name("left") == node
                    or parent.type == "update_expression"
                )
                if is_write:
                    writes[member].setdefault(group, (callback, node))
                elif parent.type != "call_expression" or _function(parent) != node:
                    reads[member].setdefault(group, callback)
        for member, mutations in writes.items():
            accesses = reads[member] | {
                group: name for group, (name, _) in mutations.items()
            }
            if len(accesses) < 2:
                continue
            group, (writer, anchor) = next(iter(mutations.items()))
            reader = next(name for other, name in accesses.items() if other != group)
            yield _finding(
                "CONC-004",
                f"Callbacks {writer} and {reader} access mutable member {member} from "
                "different groups on a multi-threaded executor without an observed lock. "
                "Review synchronization for this member.",
                anchor,
            )


def _has_lock(node: Node, source: bytes) -> bool:
    if node.type == "declaration":
        type_node = node.child_by_field_name("type")
        typename = _qualified(type_node, source).partition("<")[0]
        if typename in _LOCK_TYPES:
            return True
    return _name(_function(node), source) in {"lock", "try_lock", "unlock"}
