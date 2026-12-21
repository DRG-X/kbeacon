"""Compare code anchors with an observed ROS graph using explicit match evidence."""

import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Literal

from lens_core.models import CodeEntity, CodeRef, Endpoint, Finding, Node, QoS, Snapshot
from lens_core.rules.context import RuleConfig, RuleContext, TimerRate
from lens_core.rules.performance import TIMER_RATE_RULE

from .codegraph import CodeGraph
from .launch_sources import LaunchSource

MatchMethod = Literal["name", "launch", "topic_overlap"]
Value = str | int | float
Signature = tuple[str, str, str]

_DIRECTIONS = {"publisher": "pub", "subscriber": "sub"}
_INFRASTRUCTURE_TOPICS = {"/rosout", "/parameter_events"}
_POLICIES = (
    "reliability",
    "durability",
    "history",
    "depth",
    "deadline_ms",
    "lifespan_ms",
    "liveliness",
    "liveliness_lease_ms",
)
_UNKNOWN_QOS = {"unknown", "system_default", "best_available"}
_TYPE = re.compile(r"[a-zA-Z][a-zA-Z0-9_]*/(?:msg|srv|action)/[a-zA-Z][a-zA-Z0-9_]*")
_TOPIC = re.compile(r"(?:~/|/)?[A-Za-z_][A-Za-z0-9_]*(?:/[A-Za-z_][A-Za-z0-9_]*)*")


@dataclass(frozen=True)
class StaticNode:
    name: str
    file: str
    line: int
    col: int


@dataclass(frozen=True)
class NodeMatch:
    code: StaticNode
    runtime_fqn: str
    method: MatchMethod
    score: float


@dataclass(frozen=True)
class NodeAmbiguity:
    code: StaticNode
    runtime_fqns: tuple[str, ...]


@dataclass(frozen=True)
class GraphMismatch:
    runtime_fqn: str
    file: str
    line: int
    col: int
    topic: str | None
    field: str
    expected: Value
    observed: tuple[Value, ...]


@dataclass(frozen=True)
class WorkspaceGraphDiff:
    source_id: str
    matches: tuple[NodeMatch, ...]
    code_only: tuple[StaticNode, ...]
    runtime_only: tuple[str, ...]
    mismatches: tuple[GraphMismatch, ...]
    ambiguities: tuple[NodeAmbiguity, ...]
    rate_findings: tuple[Finding, ...] = ()


@dataclass(frozen=True)
class LaunchTopic:
    file: str
    line: int
    col: int
    node_name: str
    runtime_fqn: str
    topic: str
    message_type: str


@dataclass(frozen=True)
class _Declaration:
    node: StaticNode
    endpoints: tuple[CodeEntity, ...]


def _static_nodes(graph: CodeGraph) -> list[_Declaration]:
    owners = {(item.file, item.line, item.col): item.scope for item in graph.owners}
    endpoints: dict[tuple[str, str], list[CodeEntity]] = defaultdict(list)
    declarations: list[tuple[StaticNode, tuple[str, str] | None]] = []
    for item in graph.entities:
        scope = owners.get((item.file, item.line, item.col))
        if item.kind == "node" and not item.dynamic and item.resolved_name:
            key = (item.file, scope) if scope is not None else None
            declarations.append(
                (StaticNode(item.resolved_name, item.file, item.line, item.col), key)
            )
        elif item.kind in _DIRECTIONS and scope is not None and item.resolved_name:
            endpoints[(item.file, scope)].append(item)
    counts = Counter(scope for _, scope in declarations if scope is not None)
    return [
        _Declaration(
            node,
            tuple(endpoints[scope]) if scope is not None and counts[scope] == 1 else (),
        )
        for node, scope in declarations
    ]


def _topic_at(name: str, fqn: str, namespace: str) -> str | None:
    if _TOPIC.fullmatch(name) is None:
        return None
    if name.startswith("/"):
        return name
    if name.startswith("~/"):
        return f"{fqn}/{name[2:]}"
    return f"{namespace.rstrip('/')}/{name}"


def _topic(name: str, node: Node) -> str | None:
    return _topic_at(name, node.fqn, node.namespace)


def _resolved_remaps(
    remappings: tuple[tuple[str, str], ...], fqn: str, namespace: str
) -> dict[str, str] | None:
    resolved = {}
    for left, right in remappings:
        original = _topic_at(left, fqn, namespace)
        replacement = _topic_at(right, fqn, namespace)
        if original is None or replacement is None:
            return None
        resolved.setdefault(original, replacement)
    return resolved


def _ros_type(value: str | None) -> str | None:
    return value if value is not None and _TYPE.fullmatch(value) else None


def launch_topics(
    graph: CodeGraph, sources: tuple[LaunchSource, ...]
) -> tuple[LaunchTopic, ...]:
    """Give the editor literal launch bindings that it can check against observations."""
    if not sources:
        return ()
    declarations: dict[str, list[_Declaration]] = defaultdict(list)
    for declaration in _static_nodes(graph):
        declarations[declaration.node.file].append(declaration)
    occurrences = Counter(item.source_file for item in sources)
    bindings = []
    for source in sources:
        candidates = declarations.get(source.source_file, ())
        fqn = source.node.fqn
        if len(candidates) != 1 or occurrences[source.source_file] != 1 or not fqn:
            continue
        namespace = fqn.rpartition("/")[0]
        remaps = _resolved_remaps(source.node.remappings, fqn, namespace)
        if remaps is None:
            continue
        (declaration,) = candidates
        for endpoint in declaration.endpoints:
            topic = _topic_at(endpoint.resolved_name or "", fqn, namespace)
            type_ = _ros_type(endpoint.msg_type)
            if endpoint.dynamic or topic is None or type_ is None:
                continue
            resolved = remaps.get(topic, topic)
            if resolved != endpoint.resolved_name:
                bindings.append(
                    LaunchTopic(
                        endpoint.file,
                        endpoint.line,
                        endpoint.col,
                        declaration.node.name,
                        fqn,
                        resolved,
                        type_,
                    )
                )
    return tuple(bindings)


def _static_signatures(declaration: _Declaration, node: Node) -> set[Signature]:
    signatures: set[Signature] = set()
    for item in declaration.endpoints:
        topic = _topic(item.resolved_name or "", node)
        type_ = _ros_type(item.msg_type)
        if topic and type_ and topic not in _INFRASTRUCTURE_TOPICS:
            signatures.add((_DIRECTIONS[item.kind], topic, type_))
    return signatures


def _runtime_signatures(node: Node) -> set[Signature]:
    return {
        (item.kind, item.topic, item.type)
        for item in node.endpoints
        if item.topic not in _INFRASTRUCTURE_TOPICS
    }


def _name_matches(code_node: StaticNode, runtime_node: Node) -> bool:
    name = runtime_node.fqn if code_node.name.startswith("/") else runtime_node.name
    return code_node.name == name


def _reciprocal_matches(candidates: dict[int, dict[int, float]]) -> dict[int, int]:
    reverse: dict[int, dict[int, float]] = defaultdict(dict)
    for candidate, scores in candidates.items():
        for peer, score in scores.items():
            reverse[peer][candidate] = score

    def single_best(scores: dict[int, float]) -> int | None:
        if not scores:
            return None
        best = max(scores.values())
        winners = [candidate for candidate, score in scores.items() if score == best]
        return winners[0] if len(winners) == 1 else None

    pairs: dict[int, int] = {}
    for candidate, scores in candidates.items():
        peer = single_best(scores)
        if peer is not None and single_best(reverse[peer]) == candidate:
            pairs[candidate] = peer
    return pairs


def _known_qos(qos: QoS, field: str) -> Value | None:
    if field == "depth" and (qos.history != "keep_last" or not qos.depth):
        return None
    value = getattr(qos, field)
    if isinstance(value, str) and value not in _UNKNOWN_QOS:
        return value
    if isinstance(value, (int, float)):
        return value
    return None


def _field_diff(
    ref: StaticNode | CodeEntity,
    node: Node,
    topic: str | None,
    field: str,
    expected: Value,
    observed: tuple[Value, ...],
) -> GraphMismatch:
    return GraphMismatch(
        node.fqn, ref.file, ref.line, ref.col, topic, field, expected, observed
    )


def _qos_diffs(
    code: CodeEntity, node: Node, topic: str, endpoints: list[Endpoint]
) -> list[GraphMismatch]:
    if code.qos is None:
        return []
    differences = []
    for field in _POLICIES:
        expected = _known_qos(code.qos, field)
        if expected is None:
            continue
        values = [_known_qos(endpoint.qos, field) for endpoint in endpoints]
        if None in values or expected in values:
            continue
        observed = tuple(sorted({item for item in values if item is not None}, key=str))
        if observed:
            differences.append(
                _field_diff(code, node, topic, f"qos.{field}", expected, observed)
            )
    return differences


def _launch_remaps(
    code: list[_Declaration], runtime: list[Node], sources: tuple[LaunchSource, ...]
) -> dict[tuple[int, int], dict[str, str]]:
    by_file: dict[str, list[int]] = defaultdict(list)
    by_fqn: dict[str, list[int]] = defaultdict(list)
    for index, declaration in enumerate(code):
        by_file[declaration.node.file].append(index)
    for index, node in enumerate(runtime):
        by_fqn[node.fqn].append(index)
    matches = {}
    for source in sources:
        declarations = by_file.get(source.source_file, [])
        peers = by_fqn.get(source.node.fqn or "", [])
        if len(declarations) != 1 or len(peers) != 1:
            continue
        peer = peers[0]
        node = runtime[peer]
        remaps = _resolved_remaps(source.node.remappings, node.fqn, node.namespace)
        if remaps is not None:
            matches[declarations[0], peer] = remaps
    return matches


def _mismatches(
    code: _Declaration, node: Node, remaps: dict[str, str] | None
) -> list[GraphMismatch]:
    differences = []
    if remaps is None and not _name_matches(code.node, node):
        observed = node.fqn if code.node.name.startswith("/") else node.name
        differences.append(
            _field_diff(code.node, node, None, "name", code.node.name, (observed,))
        )

    endpoints: dict[tuple[str, str], list[Endpoint]] = defaultdict(list)
    for endpoint in node.endpoints:
        endpoints[(endpoint.kind, endpoint.topic)].append(endpoint)
    for item in code.endpoints:
        topic = _topic(item.resolved_name or "", node)
        if topic is None:
            continue
        if remaps is not None:
            topic = remaps.get(topic, topic)
        candidates = endpoints.get((_DIRECTIONS[item.kind], topic), [])
        if not candidates:
            differences.append(_field_diff(item, node, topic, "endpoint", topic, ()))
            continue
        expected_type = _ros_type(item.msg_type)
        if expected_type is not None:
            typed = [
                endpoint for endpoint in candidates if endpoint.type == expected_type
            ]
            if not typed:
                observed_types = tuple(
                    sorted({endpoint.type for endpoint in candidates})
                )
                differences.append(
                    _field_diff(
                        item, node, topic, "type", expected_type, observed_types
                    )
                )
                continue
            candidates = typed
        differences.extend(_qos_diffs(item, node, topic, candidates))
    return differences


def compare_runtime(
    graph: CodeGraph,
    snapshot: Snapshot,
    *,
    launch_sources: tuple[LaunchSource, ...] = (),
) -> WorkspaceGraphDiff:
    """Join unique names, literal launch identities, or overlapping endpoint signatures."""
    code = _static_nodes(graph)
    runtime = snapshot.nodes
    exact = {
        index: {
            peer: 1.0
            for peer, node in enumerate(runtime)
            if _name_matches(item.node, node)
        }
        for index, item in enumerate(code)
    }
    qualified = {
        index: peers
        for index, peers in exact.items()
        if code[index].node.name.startswith("/")
    }
    named = _reciprocal_matches(qualified)
    reserved = set(named.values())
    named.update(
        _reciprocal_matches(
            {
                index: {
                    peer: score for peer, score in peers.items() if peer not in reserved
                }
                for index, peers in exact.items()
                if index not in qualified
            }
        )
    )
    reserved.update(named.values())
    remaps = _launch_remaps(code, runtime, launch_sources) if launch_sources else {}
    launch_scores: dict[int, dict[int, float]] = defaultdict(dict)
    for index, peer in remaps:
        if index not in named and peer not in reserved:
            launch_scores[index][peer] = 0.9
    launched = _reciprocal_matches(launch_scores)
    reserved.update(launched.values())

    signatures = [_runtime_signatures(node) for node in runtime]
    overlaps: dict[int, dict[int, float]] = {}
    for index, item in enumerate(code):
        if index in named or index in launched or not item.endpoints:
            continue
        scores: dict[int, float] = {}
        peers = exact[index] or range(len(runtime))
        for peer in peers:
            if peer in reserved or not signatures[peer]:
                continue
            expected = _static_signatures(item, runtime[peer])
            score = len(expected & signatures[peer]) / len(expected | signatures[peer])
            if score >= 0.6:
                scores[peer] = score
        overlaps[index] = scores

    topic_matches = _reciprocal_matches(overlaps)
    matches: list[NodeMatch] = []
    mismatches: list[GraphMismatch] = []
    timers = {
        (item.file, item.publisher_line, item.publisher_col): item
        for item in graph.timer_publishers
    }
    rates: list[TimerRate] = []
    matched: tuple[
        tuple[MatchMethod, dict[int, int], dict[int, dict[int, float]]], ...
    ] = (
        ("name", named, exact),
        ("launch", launched, launch_scores),
        ("topic_overlap", topic_matches, overlaps),
    )
    for method, pairs, scores in matched:
        for index, peer in pairs.items():
            score = scores[index][peer]
            observed_remaps = (
                remaps.get((index, peer)) if method != "topic_overlap" else None
            )
            matches.append(
                NodeMatch(code[index].node, runtime[peer].fqn, method, score)
            )
            mismatches.extend(_mismatches(code[index], runtime[peer], observed_remaps))
            if method in {"name", "launch"}:
                node = runtime[peer]
                for item in code[index].endpoints:
                    if item.kind != "publisher":
                        continue
                    timer = timers.get((item.file, item.line, item.col))
                    if timer is None:
                        continue
                    topic = _topic(item.resolved_name or "", node)
                    if topic is not None and observed_remaps is not None:
                        topic = observed_remaps.get(topic, topic)
                    message_type = _ros_type(item.msg_type)
                    if topic and message_type:
                        rates.append(
                            TimerRate(
                                node.fqn,
                                topic,
                                message_type,
                                timer.period_s,
                                CodeRef(
                                    file=timer.file,
                                    line=timer.line,
                                    col=timer.col,
                                    snippet="",
                                    confidence=score,
                                ),
                            )
                        )

    paired_code = named.keys() | launched.keys() | topic_matches.keys()
    paired_runtime = reserved | set(topic_matches.values())
    ambiguities = []
    for index in range(len(code)):
        if index in paired_code:
            continue
        candidates = (
            exact[index].keys()
            | launch_scores.get(index, {}).keys()
            | overlaps.get(index, {}).keys()
        )
        if candidates:
            names = tuple(sorted(runtime[peer].fqn for peer in candidates))
            ambiguities.append(NodeAmbiguity(code[index].node, names))
    identities = Counter((item.node, item.topic) for item in rates)
    configured = tuple(
        item for item in rates if identities[(item.node, item.topic)] == 1
    )
    return WorkspaceGraphDiff(
        source_id=snapshot.source_id,
        matches=tuple(matches),
        code_only=tuple(
            item.node for index, item in enumerate(code) if index not in paired_code
        ),
        runtime_only=tuple(
            sorted(
                node.fqn
                for index, node in enumerate(runtime)
                if index not in paired_runtime
            )
        ),
        mismatches=tuple(
            sorted(
                mismatches,
                key=lambda item: (item.runtime_fqn, item.field, str(item.expected)),
            )
        ),
        ambiguities=tuple(ambiguities),
        rate_findings=tuple(
            TIMER_RATE_RULE.evaluate(
                RuleContext(snapshot, RuleConfig(timer_rates=configured))
            )
        ),
    )
