"""Preview one reliability-only change tied to observed and indexed endpoints."""

import ast
from hashlib import sha256
from io import BytesIO
from tokenize import detect_encoding

from lens_core.models import CodeEntity, Endpoint, Node, Snapshot
from lens_core.rules.qos import compare_policies

from . import _qos_cpp
from ._parameters import _arguments, _constructor, _direct_call, _node_name
from ._paths import read_workspace_file
from ._python import PythonBindings, _writes
from .authoring import PatchConflictError, PatchPreview, preview_changes
from .codegraph import MAX_SOURCE_BYTES, CodeFileAnalysis, CodeGraph, extract_code_graph
from .runtime_diff import StaticNode, _name_matches, _qos_diffs, _static_nodes, _topic
from .scanner import WorkspaceScan

_PROFILE = "rclpy.qos.QoSProfile"
_ROS_NODE = "rclpy.node.Node"
_RELIABILITY = {
    "rclpy.qos.ReliabilityPolicy.RELIABLE",
    "rclpy.qos.QoSReliabilityPolicy.RELIABLE",
}


def _observed_subscriber(
    snapshot: Snapshot, topic: str, subscriber: str
) -> tuple[Node, Endpoint]:
    nodes = [node for node in snapshot.nodes if node.fqn == subscriber]
    if not topic.startswith("/") or not subscriber.startswith("/") or len(nodes) != 1:
        raise PatchConflictError(
            "Select an exact topic and a unique observed subscriber"
        )
    (node,) = nodes
    if f"{node.namespace.rstrip('/')}/{node.name}" != subscriber:
        raise PatchConflictError("The observed subscriber name and namespace disagree")
    endpoints = [
        item for item in node.endpoints if item.kind == "sub" and item.topic == topic
    ]
    if len(endpoints) != 1 or endpoints[0].node_fqn != subscriber:
        raise PatchConflictError(
            "The topic needs a unique observed subscription on this node"
        )
    (endpoint,) = endpoints
    mismatches = [
        policies
        for peer in snapshot.nodes
        for item in peer.endpoints
        if item.kind == "pub"
        and item.topic == topic
        and item.node_fqn == peer.fqn
        and (policies := compare_policies(item, endpoint))["reliability"]
        == "incompatible"
    ]
    if not mismatches:
        raise PatchConflictError(
            "The selected subscription has no observed QOS-001 mismatch"
        )
    remaining = [
        {
            policy
            for policy, status in policies.items()
            if policy != "reliability" and status == "incompatible"
        }
        for policies in mismatches
    ]
    if all(remaining):
        names = ", ".join(sorted(set().union(*remaining)))
        raise PatchConflictError(
            f"Other observed QoS mismatches would still block the connection ({names})"
        )
    return node, endpoint


def _source_subscription(
    graph: CodeGraph, snapshot: Snapshot, node: Node, endpoint: Endpoint
) -> tuple[StaticNode, CodeEntity]:
    matches = [item for item in _static_nodes(graph) if _name_matches(item.node, node)]
    if len(matches) != 1:
        raise PatchConflictError(
            "No unique workspace declaration matches this subscriber"
        )
    (match,) = matches
    if sum(_name_matches(match.node, peer) for peer in snapshot.nodes) != 1:
        raise PatchConflictError(
            "The workspace node name matches multiple observed nodes"
        )
    candidates = [
        item
        for item in match.endpoints
        if item.kind == "subscriber"
        and _topic(item.resolved_name or "", node) == endpoint.topic
    ]
    if len(candidates) != 1:
        raise PatchConflictError("No unique source subscription matches this topic")
    (code,) = candidates
    owners = {(item.file, item.line, item.col): item.scope for item in graph.owners}
    scope = owners[code.file, code.line, code.col]
    if any(
        item.kind == "subscriber"
        and item.dynamic
        and item.file == code.file
        and owners.get((item.file, item.line, item.col)) == scope
        for item in graph.entities
    ):
        raise PatchConflictError(
            "A dynamic subscription makes this source site ambiguous"
        )
    if (
        code.msg_type != endpoint.type
        or code.qos is None
        or code.qos.reliability != "reliable"
        or _qos_diffs(code, node, endpoint.topic, [endpoint])
    ):
        raise PatchConflictError("The source and observed subscription do not agree")
    return match.node, code


def _is_anchor(node: ast.Call, ref: StaticNode | CodeEntity) -> bool:
    return (node.lineno, node.col_offset + 1) == (ref.line, ref.col)


def _subscription_call(
    module: ast.Module,
    bindings: PythonBindings,
    source_node: StaticNode,
    site: CodeEntity,
    fqn: str,
) -> ast.Call | None:
    for cls in module.body:
        if (
            not isinstance(cls, ast.ClassDef)
            or len(cls.bases) != 1
            or bindings.qualified(cls.bases[0]) != _ROS_NODE
            or cls.decorator_list
            or cls.keywords
            or {"create_subscription", "__getattribute__", "__getattr__"}
            & _writes(ast.walk(cls)).keys()
            or any(
                isinstance(item, ast.Attribute)
                and item.attr == "create_subscription"
                and isinstance(item.ctx, (ast.Store, ast.Del))
                for item in ast.walk(cls)
            )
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
        if method.decorator_list or _writes(ast.walk(method))["self"] != 1:
            continue
        calls = [
            call for stmt in method.body if (call := _direct_call(stmt)) is not None
        ]
        constructors = [call for call in calls if _constructor(call)]
        if len(constructors) != 1:
            continue
        (constructor,) = constructors
        if (
            not _is_anchor(constructor, source_node)
            or _node_name(constructor) != fqn
            or {kw.arg for kw in constructor.keywords} - {"node_name", "namespace"}
        ):
            continue
        for call in calls[calls.index(constructor) + 1 :]:
            if (
                _is_anchor(call, site)
                and isinstance(call.func, ast.Attribute)
                and call.func.attr == "create_subscription"
                and isinstance(call.func.value, ast.Name)
                and call.func.value.id == "self"
            ):
                return call
    return None


def _policy_token(
    source: bytes, source_node: StaticNode, site: CodeEntity, fqn: str
) -> ast.Attribute | None:
    try:
        if detect_encoding(BytesIO(source).readline)[0] not in {"utf-8", "utf-8-sig"}:
            return None
        module = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError):
        return None
    bindings = PythonBindings(module)
    writes = _writes(ast.walk(module))
    if writes["super"] or writes["*"]:
        return None
    call = _subscription_call(module, bindings, source_node, site, fqn)
    if call is None or any(isinstance(item, ast.Starred) for item in call.args):
        return None
    required = ("msg_type", "topic", "callback", "qos_profile")
    arguments = _arguments(call, required)
    if (
        arguments is None
        or not set(required).issubset(arguments)
        or "qos_overriding_options" in arguments
    ):
        return None
    profile = arguments.get("qos_profile")
    topic = arguments.get("topic")
    if (
        not isinstance(profile, ast.Call)
        or bindings.qualified(profile.func) != _PROFILE
        or profile.args
        or not isinstance(topic, ast.Constant)
        or topic.value != site.resolved_name
        or bindings.qualified(arguments.get("msg_type")).replace(".", "/")
        != site.msg_type
    ):
        return None
    options = _arguments(profile, ())
    policy = options.get("reliability") if options is not None else None
    if (
        not isinstance(policy, ast.Attribute)
        or (name := bindings.qualified(policy)) not in _RELIABILITY
    ):
        return None
    watched_bindings = (
        _PROFILE,
        _ROS_NODE,
        name,
        name.removesuffix("RELIABLE") + "BEST_EFFORT",
    )
    if any(
        isinstance(item, ast.Attribute)
        and isinstance(item.ctx, (ast.Store, ast.Del))
        and (target := bindings.qualified(item))
        and any(
            symbol == target or symbol.startswith(f"{target}.")
            for symbol in watched_bindings
        )
        for item in ast.walk(module)
    ):
        return None
    return policy


def _policy_edit(
    source: bytes, source_node: StaticNode, site: CodeEntity, subscriber: str
) -> tuple[int, int, bytes, bytes] | None:
    if site.file.endswith(".py"):
        token = _policy_token(source, source_node, site, subscriber)
        if token is None or token.end_lineno is None or token.end_col_offset is None:
            return None
        end = sum(map(len, source.splitlines(keepends=True)[: token.end_lineno - 1]))
        end += token.end_col_offset
        return end - len(b"RELIABLE"), end, b"RELIABLE", b"BEST_EFFORT"
    cpp_token = _qos_cpp.reliability_token(source, source_node, site, subscriber)
    if cpp_token is None:
        return None
    return cpp_token.start_byte, cpp_token.end_byte, b"reliable", b"best_effort"


def preview_qos_fix(
    workspace: WorkspaceScan, snapshot: Snapshot, topic: str, subscriber: str
) -> PatchPreview:
    """Propose a single reliability token edit for an observed QOS-001."""
    if workspace.issues:
        raise PatchConflictError("The workspace inventory has unresolved issues")
    node, endpoint = _observed_subscriber(snapshot, topic, subscriber)
    cache: dict[str, CodeFileAnalysis] = {}
    graph = extract_code_graph(workspace, cache=cache)
    source_node, site = _source_subscription(graph, snapshot, node, endpoint)
    if any(issue.path == site.file for issue in graph.issues):
        raise PatchConflictError("The matched source site must parse without errors")
    source = read_workspace_file(workspace.root, site.file, MAX_SOURCE_BYTES)
    if sha256(source).digest() != cache[site.file].digest:
        raise PatchConflictError("The source changed during QoS diagnosis")
    edit = _policy_edit(source, source_node, site, subscriber)
    if edit is None:
        raise PatchConflictError(
            "No supported inline reliability policy exists at the source site"
        )
    start, end, before, after = edit
    if source[start:end] != before:
        raise PatchConflictError(
            "The reliability token no longer matches the source anchor"
        )
    return preview_changes(
        workspace.root,
        {site.file: source[:start] + after + source[end:]},
        expected_files={site.file: source},
    )
