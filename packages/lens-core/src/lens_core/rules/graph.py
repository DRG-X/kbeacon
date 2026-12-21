"""Rules for graph connectivity and endpoint identity."""

from collections import Counter, defaultdict
from collections.abc import Mapping
from datetime import datetime

from pydantic import JsonValue

from lens_core.models import CodeRef, Endpoint, Finding
from lens_core.rules.context import RuleContext
from lens_core.rules.contract import Rule


def _names(endpoints: list[Endpoint]) -> list[str]:
    return sorted({endpoint.node_fqn for endpoint in endpoints})


def _anchors(ctx: RuleContext, names: list[str]) -> list[CodeRef]:
    candidates = (
        node.source_anchor for node in ctx.snapshot.nodes if node.fqn in names
    )
    positions = {
        (ref.file, ref.line, ref.col): ref for ref in candidates if ref is not None
    }
    return [positions[position] for position in sorted(positions)]


def _observed_seconds(
    now: datetime, since_by_name: Mapping[str, datetime], name: str
) -> float:
    since = since_by_name.get(name)
    return (now - since).total_seconds() if since is not None else 0


def _edit_distance_at_most(left: str, right: str, limit: int) -> bool:
    if abs(len(left) - len(right)) > limit:
        return False
    if left == right:
        return True
    if limit <= 0:
        return False

    # A nearby name must preserve one of these disjoint runs. Searching native strings
    # keeps unrelated topic pairs out of the dynamic-programming comparison.
    chunk = len(left) // (limit + 1)
    if chunk > 1 and not any(
        right.find(
            left[start : start + chunk], max(0, start - limit), start + chunk + limit
        )
        != -1
        for start in range(0, chunk * (limit + 1), chunk)
    ):
        return False

    previous: dict[int, int] = {
        column: column for column in range(min(len(right), limit) + 1)
    }
    overflow = limit + 1
    for row, left_char in enumerate(left, 1):
        current = {0: row} if row <= limit else {}
        for column in range(max(1, row - limit), min(len(right), row + limit) + 1):
            current[column] = min(
                previous.get(column, overflow) + 1,
                current.get(column - 1, overflow) + 1,
                previous.get(column - 1, overflow) + (left_char != right[column - 1]),
            )
        if min(current.values(), default=overflow) > limit:
            return False
        previous = current
    return previous.get(len(right), overflow) <= limit


def _similar_topic(left: str, right: str, limit: int) -> bool:
    left_base, right_base = left.rsplit("/", 1)[-1], right.rsplit("/", 1)[-1]
    return (
        left_base == right_base
        or left_base.endswith("_" + right_base)
        or right_base.endswith("_" + left_base)
        or _edit_distance_at_most(left, right, limit)
    )


def _missing_publisher(rule: Rule, ctx: RuleContext) -> list[Finding]:
    findings = []
    for topic, subscribers in ctx.subscribers.items():
        if topic in ctx.publishers:
            continue
        age = _observed_seconds(
            ctx.snapshot.ts, ctx.snapshot.observations.unpublished_since, topic
        )
        if age <= ctx.settings.unpublished_s:
            continue
        subscribers_names = _names(subscribers)
        subscriber_types = {endpoint.type for endpoint in subscribers}
        near_matches: list[JsonValue] = [
            other
            for other, publishers in ctx.publishers.items()
            if _similar_topic(topic, other, ctx.settings.topic_name_distance)
            and any(ep.type in subscriber_types for ep in publishers)
        ]
        findings.append(
            rule.finding(
                ctx,
                entities=[topic, *subscribers_names],
                title=f"No publisher on {topic}",
                summary=f"Subscribers have been visible on {topic} with no publishers for {age:.1f} seconds.",
                evidence={
                    "topic": topic,
                    "publishers": 0,
                    "subscribers": len(subscribers),
                    "observed_seconds": age,
                    "near_matches": near_matches,
                },
                fix="Start the expected publisher or verify topic names, namespaces and remappings.",
                severity="error" if topic in ctx.settings.command_topics else None,
                code_refs=_anchors(ctx, subscribers_names),
            )
        )
    return findings


def _missing_subscriber(rule: Rule, ctx: RuleContext) -> list[Finding]:
    findings = []
    action_outputs = set()
    for node in ctx.snapshot.nodes:
        for action in node.action_servers:
            prefix = f"{action.name}/_action"
            action_outputs.add(
                (node.fqn, f"{prefix}/status", "action_msgs/msg/GoalStatusArray")
            )
            action_outputs.update(
                (node.fqn, f"{prefix}/feedback", f"{action_type}_FeedbackMessage")
                for action_type in action.types
            )
    for topic, publishers in ctx.publishers.items():
        if topic in ctx.subscribers or topic in ctx.settings.fire_and_forget_topics:
            continue
        age = _observed_seconds(
            ctx.snapshot.ts, ctx.snapshot.observations.unsubscribed_since, topic
        )
        if age <= ctx.settings.unsubscribed_s:
            continue
        # An action server can be healthy while no client is tracking a goal.
        if all(
            (endpoint.node_fqn, topic, endpoint.type) in action_outputs
            for endpoint in publishers
        ):
            continue
        publishers_names = _names(publishers)
        findings.append(
            rule.finding(
                ctx,
                entities=[topic, *publishers_names],
                title=f"No subscriber on {topic}",
                summary=f"Publishers have been visible on {topic} with no subscribers for {age:.1f} seconds.",
                evidence={
                    "topic": topic,
                    "publishers": len(publishers),
                    "subscribers": 0,
                    "observed_seconds": age,
                },
                fix="Check whether the topic needs a consumer. Remove an accidental debug publisher if it is unused.",
                code_refs=_anchors(ctx, publishers_names),
            )
        )
    return findings


def _type_mismatch(rule: Rule, ctx: RuleContext) -> list[Finding]:
    findings = []
    for topic, endpoints in ctx.endpoints.items():
        if len({endpoint.type for endpoint in endpoints}) < 2:
            continue
        names = _names(endpoints)
        evidence: list[JsonValue] = [
            {"node": ep.node_fqn, "endpoint": ep.gid, "type": ep.type, "kind": ep.kind}
            for ep in sorted(
                endpoints, key=lambda endpoint: (endpoint.node_fqn, endpoint.gid)
            )
        ]
        findings.append(
            rule.finding(
                ctx,
                entities=[topic, *names],
                title=f"Multiple message types on {topic}",
                summary=f"Endpoints on {topic} disagree on the message type. Endpoints with different types cannot exchange messages.",
                evidence=evidence,
                fix="Align message types, or move unlike messages onto different topic names.",
                code_refs=_anchors(ctx, names),
            )
        )
    return findings


def _likely_remap(rule: Rule, ctx: RuleContext) -> list[Finding]:
    def is_application_topic(topic: str) -> bool:
        # ROS actions generate similarly named protocol topics for each action.
        return topic not in ctx.settings.fire_and_forget_topics and topic.rpartition(
            "/_action/"
        )[2] not in {"feedback", "status"}

    findings = []
    for publisher_topic, publishers in ctx.publishers.items():
        if not is_application_topic(publisher_topic):
            continue
        publisher_types = {ep.type for ep in publishers}
        for subscriber_topic, subscribers in ctx.subscribers.items():
            if (
                subscriber_topic == publisher_topic
                or not is_application_topic(subscriber_topic)
                or (
                    publisher_topic in ctx.subscribers
                    and subscriber_topic in ctx.publishers
                )
                or not _similar_topic(
                    publisher_topic, subscriber_topic, ctx.settings.topic_name_distance
                )
            ):
                continue
            common = sorted(publisher_types & {ep.type for ep in subscribers})
            if not common:
                continue
            publisher_names = _names(publishers)
            subscriber_names = _names(subscribers)
            findings.append(
                rule.finding(
                    ctx,
                    entities=[publisher_topic, subscriber_topic],
                    title="Potential topic name or namespace mismatch",
                    summary=f"{publisher_topic} and {subscriber_topic} are similar and share a message type. They may be an unintended split.",
                    evidence={
                        "publisher_topic": publisher_topic,
                        "subscriber_topic": subscriber_topic,
                        "types": list(common),
                        "publishers": list(publisher_names),
                        "subscribers": list(subscriber_names),
                    },
                    fix="Check whether those endpoints should share a topic. If they should, correct the spelling, namespace or remap.",
                    confidence=0.65,
                    code_refs=_anchors(ctx, publisher_names + subscriber_names),
                )
            )
    return findings


def _duplicate_names(rule: Rule, ctx: RuleContext) -> list[Finding]:
    counts = Counter(node.fqn for node in ctx.snapshot.nodes)
    return [
        rule.finding(
            ctx,
            entities=[name],
            title=f"Duplicate node name {name}",
            summary=f"The graph reports {count} nodes with the fully qualified name {name}.",
            evidence={"node": name, "instances": count},
            fix="Give each node a distinct name or namespace.",
            code_refs=_anchors(ctx, [name]),
        )
        for name, count in sorted(counts.items())
        if count > 1
    ]


def _command_contention(rule: Rule, ctx: RuleContext) -> list[Finding]:
    findings = []
    for topic in sorted(ctx.settings.command_topics & ctx.publishers.keys()):
        publishers = ctx.publishers[topic]
        if len(publishers) < 2:
            continue
        names = _names(publishers)
        participants = set(names) | set(_names(ctx.subscribers.get(topic, [])))
        if any(
            name in ctx.settings.mux_nodes
            or name.rsplit("/", 1)[-1] in ctx.settings.mux_nodes
            for name in participants
        ):
            continue
        findings.append(
            rule.finding(
                ctx,
                entities=[topic, *names],
                title=f"Competing publishers on command topic {topic}",
                summary=f"{topic} has {len(publishers)} publisher endpoints and no observed configured multiplexer on this route.",
                evidence={
                    "topic": topic,
                    "publisher_nodes": list(names),
                    "publisher_endpoints": len(publishers),
                    "recognized_mux_nodes": list(sorted(ctx.settings.mux_nodes)),
                },
                fix="Route command sources through a multiplexer or configure a single publisher for this topic.",
                code_refs=_anchors(ctx, names),
            )
        )
    return findings


def _parameter_timeouts(rule: Rule, ctx: RuleContext) -> list[Finding]:
    timeouts = ctx.snapshot.observations.parameter_service_timeouts
    present = {node.fqn for node in ctx.snapshot.nodes}
    return [
        rule.finding(
            ctx,
            entities=[name],
            title=f"Parameter service is unresponsive on {name}",
            summary=f"{name} remains visible after {timeouts[name]} consecutive parameter service timeouts. A stalled node is suspected.",
            evidence={"node": name, "consecutive_timeouts": timeouts[name]},
            fix="Check the process state and recent logs, and verify that its executor can service requests.",
            confidence=0.7,
            code_refs=_anchors(ctx, [name]),
        )
        for name in sorted(present & timeouts.keys())
        if timeouts[name] >= ctx.settings.parameter_timeout_count
    ]


def _missing_service(rule: Rule, ctx: RuleContext) -> list[Finding]:
    # The aggregate service index also includes observed clients.
    servers = {service.name for node in ctx.snapshot.nodes for service in node.services}
    clients: dict[str, set[str]] = defaultdict(set)
    for node in ctx.snapshot.nodes:
        for service in node.clients:
            clients[service.name].add(node.fqn)

    findings = []
    for name in sorted(clients.keys() - servers):
        age = _observed_seconds(
            ctx.snapshot.ts, ctx.snapshot.observations.unserved_since, name
        )
        if age <= ctx.settings.unserved_s:
            continue
        names = sorted(clients[name])
        findings.append(
            rule.finding(
                ctx,
                entities=[name, *names],
                title=f"No server for service {name}",
                summary=f"Clients for {name} have been visible with no matching service server for {age:.1f} seconds.",
                evidence={
                    "service": name,
                    "client_nodes": list(names),
                    "observed_seconds": age,
                },
                fix="Start the expected service server or verify the service name and remappings.",
                code_refs=_anchors(ctx, names),
            )
        )
    return findings


def _missing_action_server(rule: Rule, ctx: RuleContext) -> list[Finding]:
    servers: dict[str, set[str]] = defaultdict(set)
    clients: dict[str, set[str]] = defaultdict(set)
    for node in ctx.snapshot.nodes:
        for action in node.action_servers:
            servers[action.name].update(action.types)
    for node in ctx.snapshot.nodes:
        for action in node.action_clients:
            offered = servers.get(action.name)
            if offered is None or (
                offered and action.types and offered.isdisjoint(action.types)
            ):
                clients[action.name].add(node.fqn)

    return [
        rule.finding(
            ctx,
            entities=[name, *sorted(nodes)],
            title=f"No matching action server for {name}",
            summary=f"One or more clients on {name} have no matching observed server.",
            evidence={
                "action": name,
                "client_nodes": list(sorted(nodes)),
                "observed_server_types": list(sorted(servers.get(name, ()))),
            },
            fix="Start the expected action server and check the resolved name and interface type.",
            code_refs=_anchors(ctx, sorted(nodes)),
        )
        for name, nodes in sorted(clients.items())
    ]


GRAPH_RULES = (
    Rule("GRAPH-001", "connectivity", "warning", ("LIVE",), _missing_publisher),
    Rule("GRAPH-002", "connectivity", "info", ("LIVE",), _missing_subscriber),
    Rule("GRAPH-003", "connectivity", "error", ("LIVE",), _type_mismatch),
    Rule("GRAPH-004", "connectivity", "warning", ("LIVE",), _likely_remap),
    Rule("GRAPH-005", "connectivity", "error", ("LIVE",), _duplicate_names),
    Rule("GRAPH-006", "connectivity", "warning", ("LIVE",), _command_contention),
    Rule("GRAPH-007", "connectivity", "warning", ("LIVE",), _parameter_timeouts),
    Rule("GRAPH-008", "connectivity", "warning", ("LIVE",), _missing_service),
    Rule("GRAPH-009", "connectivity", "info", ("LIVE",), _missing_action_server),
)
