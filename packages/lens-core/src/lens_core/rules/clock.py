"""Rules for simulated clocks and observed header timestamps."""

from datetime import timedelta

from pydantic import JsonValue

from lens_core.models import CLOCK_MESSAGE_TYPE, Finding
from lens_core.rules.context import RuleContext
from lens_core.rules.contract import Rule


def _mixed_clocks(rule: Rule, ctx: RuleContext) -> list[Finding]:
    clock = ctx.snapshot.clock
    contradictory = set(clock.sim_time_nodes) & set(clock.system_time_nodes)
    simulated = sorted(set(clock.sim_time_nodes) - contradictory)
    system = sorted(set(clock.system_time_nodes) - contradictory)
    if not simulated or not system:
        return []
    return [
        rule.finding(
            ctx,
            entities=sorted(simulated + system),
            title="Nodes are using different clocks",
            summary="Some observed nodes have use_sim_time enabled and others have it disabled.",
            evidence={
                "simulated_time_nodes": list(simulated),
                "system_time_nodes": list(system),
            },
            fix="Set use_sim_time consistently for nodes that exchange stamped messages.",
        )
    ]


def _missing_clock(rule: Rule, ctx: RuleContext) -> list[Finding]:
    clock = ctx.snapshot.clock
    types = {endpoint.type for endpoint in ctx.publishers.get("/clock", [])}
    if (
        not clock.sim_time_nodes
        or clock.clock_present is not False
        or clock.clock_publisher is not None
        or CLOCK_MESSAGE_TYPE in types
    ):
        return []
    nodes = sorted(set(clock.sim_time_nodes))
    evidence: dict[str, JsonValue] = {
        "clock_publishers": 0,
        "simulated_time_nodes": list(nodes),
    }
    if types:
        evidence["observed_clock_topic_types"] = list(sorted(types))
    return [
        rule.finding(
            ctx,
            entities=["/clock", *nodes],
            title="Simulated time is enabled without a clock publisher",
            summary="The graph reports no rosgraph_msgs/msg/Clock publisher on /clock while observed nodes have use_sim_time enabled.",
            evidence=evidence,
            fix="Start the simulator or clock bridge, or use system time when simulation is not intended.",
        )
    ]


def _header_offsets(rule: Rule, ctx: RuleContext) -> list[Finding]:
    findings = []
    threshold_ns = round(ctx.settings.header_offset_s * 1_000_000_000)
    for topic, stats in ctx.stats.items():
        evidence: list[JsonValue] = []
        for sample in stats.header_samples:
            offset_ns = (
                sample.stamp_ns - sample.clock_ns
                if sample.clock_ns is not None
                else None
            )
            if sample.stamp_ns != 0 and (
                offset_ns is None or abs(offset_ns) <= threshold_ns
            ):
                continue
            evidence.append(
                {
                    "frame_id": sample.frame_id,
                    # Exact nanosecond counters exceed JavaScript's safe integer range.
                    "stamp_ns": str(sample.stamp_ns),
                    "clock_ns": str(sample.clock_ns)
                    if sample.clock_ns is not None
                    else None,
                    "offset_ms": offset_ns / 1_000_000
                    if offset_ns is not None
                    else None,
                    "reason": "zero_stamp"
                    if sample.stamp_ns == 0
                    else "beyond_offset_threshold",
                }
            )
        if evidence:
            findings.append(
                rule.finding(
                    ctx,
                    entities=[topic],
                    title=f"Header timestamp outside the expected range on {topic}",
                    summary=f"Observed headers on {topic} have zero timestamps or differ from the comparable clock by more than {ctx.settings.header_offset_s:g} seconds.",
                    evidence=evidence,
                    fix="Stamp messages with the publisher's ROS clock and verify clock agreement with the observer.",
                )
            )
    return findings


def _clock_jump(rule: Rule, ctx: RuleContext) -> list[Finding]:
    clock = ctx.snapshot.clock
    event = clock.backward_jump
    if (
        clock.clock_present is not True
        or event is None
        or event.observed_at > ctx.snapshot.ts
        or ctx.snapshot.ts - event.observed_at
        > timedelta(seconds=ctx.settings.clock_jump_window_s)
    ):
        return []
    delta = int(event.current_ns) - int(event.previous_ns)
    if delta >= 0:
        return []
    return [
        rule.finding(
            ctx,
            entities=["/clock"],
            title="Observed simulation clock moved backwards",
            summary="A received /clock sample was earlier than the preceding sample from the observed graph.",
            evidence={
                "previous_ns": event.previous_ns,
                "current_ns": event.current_ns,
                "delta_ns": str(delta),
                "observed_at": event.observed_at.isoformat(),
            },
            fix="Check simulator or recording resets, clock publishers and node handling of backward time jumps.",
        )
    ]


TIME_RULES = (
    Rule("TIME-001", "time", "error", ("LIVE",), _mixed_clocks),
    Rule("TIME-002", "time", "error", ("LIVE",), _missing_clock),
    Rule("TIME-003", "time", "info", ("LIVE",), _clock_jump),
    Rule("TIME-004", "time", "warning", ("LIVE",), _header_offsets),
)
