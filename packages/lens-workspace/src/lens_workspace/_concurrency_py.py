"""Read literal rclpy callback registrations and their directly executed code."""

import ast
from collections import defaultdict
from collections.abc import Iterable, Iterator
from typing import Literal

from ._concurrency_types import ConcurrencyCode, ConcurrencyFinding, Group
from ._python import PythonBindings as _Bindings
from ._python import _writes

Callback = ast.FunctionDef | ast.AsyncFunctionDef | ast.Lambda

_EXECUTORS = {
    "rclpy.executors.SingleThreadedExecutor": "single",
    "rclpy.executors.MultiThreadedExecutor": "multi",
}
_NODE_TYPES = {"rclpy.node.Node", "rclpy.lifecycle.LifecycleNode"}
_GROUPS: dict[str, Literal["exclusive", "reentrant"]] = {
    "rclpy.callback_groups.MutuallyExclusiveCallbackGroup": "exclusive",
    "rclpy.callback_groups.ReentrantCallbackGroup": "reentrant",
}
_DEFAULT_GROUP: Group = ("default_callback_group", "exclusive")
_REGISTRATIONS = {
    "create_subscription": (2, None),
    "create_service": (2, None),
    "create_timer": (1, 2),
    "create_guard_condition": (0, 1),
}
_RESOURCES = {"create_publisher", "create_subscription", "create_timer"}
_SPIN = {"rclpy.spin_once", "rclpy.spin_until_future_complete"}
_BLOCKING = {
    "builtins.input",
    "builtins.open",
    "cv2.waitKey",
    "io.open",
    "socket.create_connection",
    "subprocess.call",
    "subprocess.check_call",
    "subprocess.check_output",
    "subprocess.run",
    "time.sleep",
    "urllib.request.urlopen",
    *(
        f"requests.{method}"
        for method in ("get", "post", "put", "patch", "delete", "request")
    ),
}
_PATH_IO = {"open", "read_text", "read_bytes", "write_text", "write_bytes"}
_SCOPES = (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)


def _walk(
    roots: Iterable[ast.AST],
) -> Iterator[tuple[ast.AST, bool, bool]]:
    """Walk executed expressions in a body with loop and context-manager markers."""
    pending = [(node, False, False) for node in reversed(tuple(roots))]
    while pending:
        node, in_loop, in_context = pending.pop()
        if isinstance(node, _SCOPES):
            continue
        yield node, in_loop, in_context
        is_context = isinstance(node, (ast.With, ast.AsyncWith))
        is_loop = isinstance(node, (ast.For, ast.AsyncFor, ast.While))
        for field, value in reversed(tuple(ast.iter_fields(node))):
            children = value if isinstance(value, list) else [value]
            for child in reversed(children):
                if isinstance(child, ast.AST):
                    pending.append(
                        (
                            child,
                            in_loop or (is_loop and field in {"body", "test"}),
                            in_context or (is_context and field == "body"),
                        )
                    )


def _attribute(node: ast.AST | None) -> str | None:
    if (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "self"
    ):
        return node.attr
    return None


def _assignment(statement: ast.stmt) -> tuple[ast.expr, ast.expr] | None:
    if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
        return statement.targets[0], statement.value
    if isinstance(statement, ast.AnnAssign) and statement.value is not None:
        return statement.target, statement.value
    return None


def _argument(call: ast.Call, name: str, index: int | None) -> ast.expr | None:
    for keyword in call.keywords:
        if keyword.arg == name:
            return keyword.value
    if index is not None and index < len(call.args):
        return call.args[index]
    return None


def _none(node: ast.AST | None) -> bool:
    return node is None or isinstance(node, ast.Constant) and node.value is None


def _unpacked(call: ast.Call) -> bool:
    return any(keyword.arg is None for keyword in call.keywords) or any(
        isinstance(arg, ast.Starred) for arg in call.args
    )


def _group(call: ast.Call, index: int | None, groups: dict[str, Group]) -> Group | None:
    node = _argument(call, "callback_group", index)
    if _unpacked(call):
        return None
    if _none(node) or _attribute(node) == _DEFAULT_GROUP[0]:
        return _DEFAULT_GROUP
    return groups.get(_attribute(node) or "")


def _executor_mode(value: ast.AST | None, bindings: _Bindings) -> str | None:
    if not isinstance(value, ast.Call) or _unpacked(value):
        return None
    mode = _EXECUTORS.get(bindings.qualified(value.func))
    threads = _argument(value, "num_threads", 0)
    if mode == "multi" and isinstance(threads, ast.Constant) and threads.value == 1:
        return "single"
    if mode == "multi" and (
        not isinstance(threads, ast.Constant)
        or type(threads.value) is not int
        or threads.value < 2
    ):
        return None
    return mode


def _execution_modes(
    module: ast.Module, bindings: _Bindings, node_types: set[str]
) -> dict[str, set[str]]:
    """Resolve local node instances supplied to literal executor calls."""
    modes: dict[str, set[str]] = defaultdict(set)
    for body in [
        module.body,
        *(
            node.body
            for node in module.body
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ),
    ]:
        writes = _writes(node for root in body for node, _, _ in _walk((root,)))
        constructors: dict[str, str] = {}
        executors: dict[str, str] = {}

        def node_type(value: ast.AST | None) -> str | None:
            if isinstance(value, ast.Name):
                return constructors.get(value.id)
            if (
                isinstance(value, ast.Call)
                and isinstance(value.func, ast.Name)
                and not writes[value.func.id]
                and value.func.id in node_types
            ):
                return value.func.id
            return None

        for statement in body:
            pair = _assignment(statement)
            if not pair or not isinstance(pair[0], ast.Name) or writes[pair[0].id] != 1:
                continue
            name, value = pair[0].id, pair[1]
            kind = node_type(value)
            if kind:
                constructors[name] = kind
            mode = _executor_mode(value, bindings)
            if mode:
                executors[name] = mode

        enrolled: list[tuple[str, str]] = []
        spinning: set[str] = set()
        for call, _, _ in _walk(body):
            if not isinstance(call, ast.Call) or _unpacked(call):
                continue
            if bindings.qualified(call.func) == "rclpy.spin":
                kind = node_type(_argument(call, "node", 0))
                executor = _argument(call, "executor", 1)
                if _none(executor):
                    mode = "single"
                elif isinstance(executor, ast.Name):
                    mode = executors.get(executor.id)
                else:
                    mode = _executor_mode(executor, bindings)
                if kind and mode:
                    modes[kind].add(mode)
            if not isinstance(call.func, ast.Attribute) or not isinstance(
                call.func.value, ast.Name
            ):
                continue
            name = call.func.value.id
            if name not in executors:
                continue
            if call.func.attr in {"spin", "spin_once", "spin_until_future_complete"}:
                spinning.add(name)
            if call.func.attr == "add_node":
                kind = node_type(_argument(call, "node", 0))
                if kind:
                    enrolled.append((kind, name))
        for kind, name in enrolled:
            if name in spinning:
                modes[kind].add(executors[name])
    return modes


def _collect_callbacks(
    methods: dict[str, ast.FunctionDef | ast.AsyncFunctionDef],
    groups: dict[str, Group],
) -> dict[Callback, set[Group | None]]:
    callbacks: dict[Callback, set[Group | None]] = defaultdict(set)
    for method in methods.values():
        for call, _, _ in _walk(method.body):
            if not isinstance(call, ast.Call):
                continue
            registration = _attribute(call.func)
            if registration is None or registration in methods:
                continue
            positions = _REGISTRATIONS.get(registration)
            if positions is None:
                continue
            index, group_index = positions
            target = _argument(call, "callback", index)
            callback = (
                target
                if isinstance(target, ast.Lambda)
                else methods.get(_attribute(target) or "")
            )
            if callback is not None:
                callbacks[callback].add(_group(call, group_index, groups))
    return callbacks


def _member_assignments(
    owner: ast.ClassDef,
    constructor: ast.FunctionDef | ast.AsyncFunctionDef | None,
) -> Iterator[tuple[str, ast.Call]]:
    if constructor is None:
        return
    writes: dict[str, int] = defaultdict(int)
    for node in ast.walk(owner):
        name = _attribute(node)
        if (
            name
            and isinstance(node, ast.Attribute)
            and isinstance(node.ctx, (ast.Store, ast.Del))
        ):
            writes[name] += 1
    for statement in constructor.body:
        pair = _assignment(statement)
        if not pair:
            continue
        name = _attribute(pair[0])
        if name and writes[name] == 1 and isinstance(pair[1], ast.Call):
            yield name, pair[1]


def _blocking_call(call: ast.Call, bindings: _Bindings) -> str | None:
    qualified = bindings.qualified(call.func)
    if qualified in _BLOCKING:
        return qualified
    if (
        isinstance(call.func, ast.Attribute)
        and call.func.attr in _PATH_IO
        and isinstance(call.func.value, ast.Call)
        and bindings.qualified(call.func.value.func) == "pathlib.Path"
    ):
        return f"pathlib.Path.{call.func.attr}"
    return None


def _finding(
    code: ConcurrencyCode, detail: str, anchor: ast.expr
) -> ConcurrencyFinding:
    return ConcurrencyFinding(code, detail, anchor.lineno, anchor.col_offset + 1)


def _call_findings(
    call: ast.Call,
    bindings: _Bindings,
    name: str,
    groups: set[Group | None],
    clients: dict[str, Group | None],
    methods: set[str],
    single: bool,
    in_loop: bool,
) -> Iterator[ConcurrencyFinding]:
    function = call.func
    if isinstance(function, ast.Attribute):
        client = _attribute(function.value)
        if client in clients:
            group = clients[client]
            shared = group is not None and group[1] == "exclusive" and group in groups
            if function.attr == "call" and (single or shared):
                reason = (
                    "the node uses a single-threaded executor"
                    if single
                    else "the callback and client share a mutually exclusive group"
                )
                yield _finding(
                    "CONC-001",
                    f"Callback {name} calls service client {client} synchronously while "
                    f"{reason}. Use call_async() and handle the result separately.",
                    call,
                )
            if function.attr == "wait_for_service" and in_loop:
                yield _finding(
                    "CONC-002",
                    f"Callback {name} waits for service client {client} in a loop. "
                    "Check readiness asynchronously.",
                    call,
                )
    operation = bindings.qualified(function)
    if operation in _SPIN:
        yield _finding(
            "CONC-002",
            f"Callback {name} calls {operation}(). Let the owning executor run "
            "the completion callback.",
            call,
        )
    blocking = _blocking_call(call, bindings)
    if blocking:
        yield _finding(
            "CONC-003",
            f"Callback {name} invokes blocking operation {blocking}(). "
            "Move blocking work off the executor callback.",
            call,
        )
    resource = _attribute(function)
    if resource in _RESOURCES and resource not in methods:
        yield _finding(
            "CONC-005",
            f"Callback {name} calls {resource}(), which can create a resource on every "
            "invocation. Initialize the resource once.",
            call,
        )


def _owner_findings(
    owner: ast.ClassDef, bindings: _Bindings, modes: set[str]
) -> Iterator[ConcurrencyFinding]:
    methods = {
        node.name: node
        for node in owner.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and (args := [*node.args.posonlyargs, *node.args.args])
        and args[0].arg == "self"
    }
    assignments = dict(_member_assignments(owner, methods.get("__init__")))
    groups: dict[str, Group] = {}
    for name, expr in assignments.items():
        kind = _GROUPS.get(bindings.qualified(expr.func))
        if kind:
            groups[name] = (name, kind)
    clients = {
        name: _group(expr, None, groups)
        for name, expr in assignments.items()
        if _attribute(expr.func) == "create_client" and "create_client" not in methods
    }
    callbacks = _collect_callbacks(methods, groups)
    reads: dict[str, dict[Group, tuple[str, ast.Attribute]]] = defaultdict(dict)
    writes: dict[str, dict[Group, tuple[str, ast.Attribute]]] = defaultdict(dict)
    method_names = set(methods)
    for callback, assigned in callbacks.items():
        name = callback.name if not isinstance(callback, ast.Lambda) else "<lambda>"
        roots = [callback.body] if isinstance(callback, ast.Lambda) else callback.body
        group = next(iter(assigned)) if len(assigned) == 1 else None
        nodes = list(_walk(roots))
        manual_lock = any(
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in {"acquire", "release"}
            for node, _, _ in nodes
        )
        subscript_writes = {
            node.value
            for node, _, _ in nodes
            if isinstance(node, ast.Subscript)
            and isinstance(node.ctx, (ast.Store, ast.Del))
        }
        for node, in_loop, in_context in nodes:
            if isinstance(node, ast.Call):
                yield from _call_findings(
                    node,
                    bindings,
                    name,
                    assigned,
                    clients,
                    method_names,
                    "single" in modes,
                    in_loop,
                )
            if (
                "multi" in modes
                and group
                and isinstance(node, ast.Attribute)
                and not (in_context or manual_lock)
            ):
                member = _attribute(node)
                if member is not None:
                    is_write = (
                        isinstance(node.ctx, (ast.Store, ast.Del))
                        or node in subscript_writes
                    )
                    (writes if is_write else reads)[member].setdefault(
                        group, (name, node)
                    )
    for member, mutations in writes.items():
        accesses = reads[member] | mutations
        if len(accesses) < 2:
            continue
        group, (writer, anchor) = next(iter(mutations.items()))
        reader = next(name for other, (name, _) in accesses.items() if other != group)
        yield _finding(
            "CONC-004",
            f"Callbacks {writer} and {reader} access mutable member self.{member} from "
            "different groups on a multi-threaded executor without an enclosing context "
            "manager at the reported accesses. Review synchronization for this member.",
            anchor,
        )


def check_python(module: ast.Module) -> Iterator[ConcurrencyFinding]:
    bindings = _Bindings(module)
    owners = {
        node.name: node
        for node in module.body
        if isinstance(node, ast.ClassDef)
        and any(bindings.qualified(base) in _NODE_TYPES for base in node.bases)
    }
    modes = _execution_modes(module, bindings, set(owners))
    for name, owner in owners.items():
        yield from _owner_findings(owner, bindings, modes.get(name, set()))
