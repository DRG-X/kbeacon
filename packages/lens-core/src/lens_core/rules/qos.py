"""Compatibility diagnostics based on DDS offered and requested policies."""

from collections import defaultdict
from collections.abc import Callable, Sequence
from typing import Literal, TypedDict, cast

from pydantic import JsonValue

from lens_core.models import CodeRef, Endpoint, Evidence, Finding, Snapshot
from lens_core.rules.context import RuleConfig, RuleContext
from lens_core.rules.contract import Rule

Compatibility = Literal[
    "incompatible", "compatible", "different_message_type", "unknown"
]
PairCheck = Callable[[Endpoint, Endpoint], Compatibility]


class PolicyCompatibility(TypedDict):
    reliability: Compatibility
    durability: Compatibility
    deadline: Compatibility
    liveliness: Compatibility
    liveliness_lease: Compatibility


def _ordered_policy(
    offered: str, requested: str, weaker: str, stronger: str
) -> Compatibility:
    if offered not in {weaker, stronger} or requested not in {weaker, stronger}:
        return "unknown"
    return (
        "incompatible" if offered == weaker and requested == stronger else "compatible"
    )


def compare_reliability(publisher: Endpoint, subscriber: Endpoint) -> Compatibility:
    if publisher.type != subscriber.type:
        return "different_message_type"
    return _ordered_policy(
        publisher.qos.reliability, subscriber.qos.reliability, "best_effort", "reliable"
    )


def _durability(publisher: Endpoint, subscriber: Endpoint) -> Compatibility:
    if publisher.type != subscriber.type:
        return "different_message_type"
    return _ordered_policy(
        publisher.qos.durability,
        subscriber.qos.durability,
        "volatile",
        "transient_local",
    )


def _duration(
    offered: float | None,
    requested: float | None,
    offered_infinite: bool,
    requested_infinite: bool,
) -> Compatibility:
    if requested_infinite:
        return "compatible" if offered is not None or offered_infinite else "unknown"
    if requested is None:
        return "unknown"
    if offered_infinite:
        return "incompatible"
    if offered is None:
        return "unknown"
    return "incompatible" if offered > requested else "compatible"


def _deadline(publisher: Endpoint, subscriber: Endpoint) -> Compatibility:
    if publisher.type != subscriber.type:
        return "different_message_type"
    offered, requested = publisher.qos, subscriber.qos
    return _duration(
        offered.deadline_ms,
        requested.deadline_ms,
        offered.deadline_infinite,
        requested.deadline_infinite,
    )


def _liveliness_kind(publisher: Endpoint, subscriber: Endpoint) -> Compatibility:
    if publisher.type != subscriber.type:
        return "different_message_type"
    return _ordered_policy(
        publisher.qos.liveliness,
        subscriber.qos.liveliness,
        "automatic",
        "manual_by_topic",
    )


def _lease(publisher: Endpoint, subscriber: Endpoint) -> Compatibility:
    if publisher.type != subscriber.type:
        return "different_message_type"
    offered, requested = publisher.qos, subscriber.qos
    return _duration(
        offered.liveliness_lease_ms,
        requested.liveliness_lease_ms,
        offered.liveliness_lease_infinite,
        requested.liveliness_lease_infinite,
    )


def _liveliness(publisher: Endpoint, subscriber: Endpoint) -> Compatibility:
    kind, lease = _liveliness_kind(publisher, subscriber), _lease(publisher, subscriber)
    if "incompatible" in (kind, lease):
        return "incompatible"
    return lease if kind == "compatible" else kind


def compare_policies(publisher: Endpoint, subscriber: Endpoint) -> PolicyCompatibility:
    """Report the status of each DDS policy without inferring middleware defaults."""
    return {
        "reliability": compare_reliability(publisher, subscriber),
        "durability": _durability(publisher, subscriber),
        "deadline": _deadline(publisher, subscriber),
        "liveliness": _liveliness_kind(publisher, subscriber),
        "liveliness_lease": _lease(publisher, subscriber),
    }


def compatibility_table(
    publishers: Sequence[Endpoint], subscribers: Sequence[Endpoint]
) -> list[JsonValue]:
    """List the observed publisher/subscriber profile and each negotiated policy."""
    return [
        {
            "publisher": publisher.node_fqn,
            "publisher_gid": publisher.gid,
            "offered": publisher.qos.reliability,
            "subscriber": subscriber.node_fqn,
            "subscriber_gid": subscriber.gid,
            "requested": subscriber.qos.reliability,
            "publisher_type": publisher.type,
            "subscriber_type": subscriber.type,
            **cast(dict[str, JsonValue], compare_policies(publisher, subscriber)),
            "offered_qos": publisher.qos.model_dump(mode="json"),
            "requested_qos": subscriber.qos.model_dump(mode="json"),
        }
        for publisher in sorted(
            publishers, key=lambda endpoint: (endpoint.node_fqn, endpoint.gid)
        )
        for subscriber in sorted(
            subscribers, key=lambda endpoint: (endpoint.node_fqn, endpoint.gid)
        )
    ]


def _source_refs(endpoints: Sequence[Endpoint]) -> list[CodeRef]:
    positions = {
        (ref.file, ref.line, ref.col): ref
        for endpoint in endpoints
        if (ref := endpoint.source_anchor) is not None
    }
    return [positions[position] for position in sorted(positions)]


def _incompatible_pairs(
    rule: Rule,
    ctx: RuleContext,
    *,
    check: PairCheck,
    title: str,
    summary: str,
    fix: str,
) -> list[Finding]:
    findings = []
    for topic in sorted(ctx.publishers.keys() & ctx.subscribers.keys()):
        publishers, subscribers = ctx.publishers[topic], ctx.subscribers[topic]
        if rule.id == "QOS-001":
            offered = {
                endpoint.type
                for endpoint in publishers
                if endpoint.qos.reliability == "best_effort"
            }
            requested = {
                endpoint.type
                for endpoint in subscribers
                if endpoint.qos.reliability == "reliable"
            }
            if offered.isdisjoint(requested):
                continue
        affected = [
            endpoint
            for publisher in publishers
            for subscriber in subscribers
            if check(publisher, subscriber) == "incompatible"
            for endpoint in (publisher, subscriber)
        ]
        if not affected:
            continue
        findings.append(
            rule.finding(
                ctx,
                entities=[topic, *sorted({endpoint.node_fqn for endpoint in affected})],
                title=f"{title} on {topic}",
                summary=summary,
                evidence=compatibility_table(publishers, subscribers),
                evidence_label="reliability" if rule.id == "QOS-001" else "qos",
                fix=fix,
                code_refs=_source_refs(affected),
            )
        )
    return findings


def _reliability(rule: Rule, ctx: RuleContext) -> list[Finding]:
    return _incompatible_pairs(
        rule,
        ctx,
        check=compare_reliability,
        title="Reliability mismatch",
        summary="A publisher offers BEST_EFFORT and a subscriber requests RELIABLE. Those endpoints cannot connect.",
        fix="Use BEST_EFFORT for the subscriber if loss is acceptable, or configure the publisher as RELIABLE.",
    )


def _durability_mismatch(rule: Rule, ctx: RuleContext) -> list[Finding]:
    return _incompatible_pairs(
        rule,
        ctx,
        check=_durability,
        title="Durability mismatch",
        summary="A publisher offers VOLATILE durability and a subscriber requests TRANSIENT_LOCAL. Those endpoints cannot connect.",
        fix="Set compatible durability on both endpoints. Use TRANSIENT_LOCAL on both when late joiners need historical data.",
    )


def _deadline_mismatch(rule: Rule, ctx: RuleContext) -> list[Finding]:
    return _incompatible_pairs(
        rule,
        ctx,
        check=_deadline,
        title="Deadline mismatch",
        summary="A subscriber requests a shorter deadline than a publisher offers. Those endpoints cannot connect.",
        fix="Relax the subscriber deadline or configure a publisher deadline it can meet and that satisfies the subscriber.",
    )


def _liveliness_mismatch(rule: Rule, ctx: RuleContext) -> list[Finding]:
    return _incompatible_pairs(
        rule,
        ctx,
        check=_liveliness,
        title="Liveliness mismatch",
        summary="A publisher's liveliness policy or lease does not meet a subscriber's request. Those endpoints cannot connect.",
        fix="Align the two endpoints' liveliness policies and lease durations with the application's needs.",
    )


def _with_qos_table(finding: Finding, ctx: RuleContext, topic: str) -> Finding:
    finding.evidence.append(
        Evidence(
            id=f"{finding.id}:qos",
            kind="table",
            payload=compatibility_table(
                ctx.publishers[topic], ctx.subscribers.get(topic, [])
            ),
        )
    )
    return finding


def _costly_reliability(rule: Rule, ctx: RuleContext) -> list[Finding]:
    findings = []
    for topic, stats in ctx.stats.items():
        publishers = ctx.publishers.get(topic, [])
        if (
            not publishers
            or not stats.hz_avg
            or stats.bw_bytes_s <= ctx.settings.reliable_sensor_bandwidth_bytes_s
        ):
            continue
        message_types = {endpoint.type for endpoint in publishers}
        if not message_types <= ctx.settings.high_bandwidth_sensor_types or any(
            endpoint.qos.reliability != "reliable" for endpoint in publishers
        ):
            continue
        average_size = stats.bw_bytes_s / stats.hz_avg
        if average_size <= ctx.settings.reliable_sensor_message_bytes:
            continue
        finding = rule.finding(
            ctx,
            entities=[topic, *sorted({endpoint.node_fqn for endpoint in publishers})],
            title=f"RELIABLE QoS on high-bandwidth sensor topic {topic}",
            summary=f"All observed publishers on {topic} offer RELIABLE and observed traffic averages {average_size:g} bytes per message at {stats.bw_bytes_s:g} bytes per second. Retransmissions may add transport load.",
            evidence={
                "types": list(sorted(message_types)),
                "reliability": "reliable",
                "average_message_bytes": average_size,
                "bytes_per_second": stats.bw_bytes_s,
                "sample_window_s": stats.window_s,
            },
            fix="If consumers tolerate loss, consider the sensor-data QoS profile with a small history depth.",
            confidence=0.8,
            code_refs=_source_refs(publishers),
        )
        findings.append(_with_qos_table(finding, ctx, topic))
    return findings


def _volatile_latched_topic(rule: Rule, ctx: RuleContext) -> list[Finding]:
    findings = []
    for topic in sorted(ctx.settings.latched_topics & ctx.publishers.keys()):
        publishers = [
            endpoint
            for endpoint in ctx.publishers[topic]
            if endpoint.qos.durability == "volatile"
        ]
        if not publishers:
            continue
        finding = rule.finding(
            ctx,
            entities=[topic, *sorted({endpoint.node_fqn for endpoint in publishers})],
            title=f"VOLATILE publisher on latched-style topic {topic}",
            summary=f"An observed publisher on {topic} uses VOLATILE. Late joiners cannot receive that publisher's earlier samples.",
            evidence={
                "topic": topic,
                "volatile_publishers": list(
                    sorted({endpoint.node_fqn for endpoint in publishers})
                ),
            },
            fix="Use TRANSIENT_LOCAL with appropriate history when late joiners need the current state.",
            code_refs=_source_refs(publishers),
        )
        findings.append(_with_qos_table(finding, ctx, topic))
    return findings


def _mixed_publisher_profiles(rule: Rule, ctx: RuleContext) -> list[Finding]:
    findings = []
    for topic, publishers in ctx.publishers.items():
        groups: dict[str, list[Endpoint]] = defaultdict(list)
        for publisher in publishers:
            groups[publisher.type].append(publisher)
        for message_type, endpoints in sorted(groups.items()):
            if len(endpoints) < 2:
                continue
            policies: dict[str, set[str | int | float]] = defaultdict(set)
            for endpoint in endpoints:
                qos = endpoint.qos
                for name, value in (
                    ("reliability", qos.reliability),
                    ("durability", qos.durability),
                    ("history", qos.history),
                    ("liveliness", qos.liveliness),
                ):
                    if value not in {"unknown", "system_default", "best_available"}:
                        policies[name].add(value)
                if qos.history == "keep_last" and qos.depth:
                    policies["depth"].add(qos.depth)
                for name, duration, infinite in (
                    ("deadline_ms", qos.deadline_ms, qos.deadline_infinite),
                    ("lifespan_ms", qos.lifespan_ms, False),
                    (
                        "liveliness_lease_ms",
                        qos.liveliness_lease_ms,
                        qos.liveliness_lease_infinite,
                    ),
                ):
                    if infinite:
                        policies[name].add("infinite")
                    elif duration is not None:
                        policies[name].add(duration)
            differing: dict[str, JsonValue] = {
                name: sorted(values, key=str)
                for name, values in sorted(policies.items())
                if len(values) > 1
            }
            if not differing:
                continue
            finding = rule.finding(
                ctx,
                entities=[
                    topic,
                    *sorted({endpoint.node_fqn for endpoint in endpoints}),
                ],
                title=f"Publishers offer different QoS profiles on {topic}",
                summary=f"Publishers of {message_type} declare different values for one or more QoS policies.",
                evidence={
                    "topic": topic,
                    "type": message_type,
                    "differing_policies": differing,
                },
                fix="Review the publisher roles and standardize these policies where subscribers expect equivalent delivery.",
                detail_key=message_type,
                code_refs=_source_refs(endpoints),
            )
            findings.append(_with_qos_table(finding, ctx, topic))
    return findings


QOS_RULES = (
    Rule("QOS-001", "qos", "error", ("LIVE",), _reliability),
    Rule("QOS-002", "qos", "error", ("LIVE",), _durability_mismatch),
    Rule("QOS-003", "qos", "error", ("LIVE",), _deadline_mismatch),
    Rule("QOS-004", "qos", "error", ("LIVE",), _liveliness_mismatch),
    Rule("QOS-005", "qos", "warning", ("LIVE",), _costly_reliability),
    Rule("QOS-006", "qos", "warning", ("LIVE",), _volatile_latched_topic),
    Rule("QOS-008", "qos", "info", ("LIVE",), _mixed_publisher_profiles),
)


def reliability_mismatches(snapshot: Snapshot) -> list[Finding]:
    """Evaluate only QOS-001 for callers that need the isolated rule."""
    return QOS_RULES[0].evaluate(RuleContext(snapshot, RuleConfig()))
