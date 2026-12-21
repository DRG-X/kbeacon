"""Rules for observed TF topology, timing and topic selection."""

import re
from collections import defaultdict
from collections.abc import Iterator
from datetime import timedelta
from decimal import Decimal
from sys import float_info

from pydantic import JsonValue

from lens_core.models import Finding, LogEntry, TfFrame
from lens_core.rules.context import RuleContext
from lens_core.rules.contract import Rule

_LOG_TIME = r"-?[0-9]{1,12}(?:\.[0-9]{1,9})?"
_EXTRAPOLATION = re.compile(
    rf"\bLookup would require extrapolation into the (?P<direction>past|future)\.\s+"
    rf"Requested time (?P<requested>{_LOG_TIME}) but the "
    rf"(?:earliest|latest) data is at time (?P<available>{_LOG_TIME})(?!\d|\.\d)\b",
    re.IGNORECASE,
)
_SINGLE_TIME_EXTRAPOLATION = re.compile(
    rf"\bLookup would require extrapolation at time (?P<requested>{_LOG_TIME}),\s*"
    rf"but only time (?P<available>{_LOG_TIME}) is in the buffer\b",
    re.IGNORECASE,
)
_LOOKUP_FRAMES = re.compile(
    r"when looking up transform from frame \[([^\]\r\n]{1,256})\] to frame \[([^\]\r\n]{1,256})\]",
    re.IGNORECASE,
)
_UNKNOWN_FRAME = re.compile(
    r'"([^"\r\n]{1,256})" passed to (?:lookupTransform|canTransform) argument '
    r"(?:target|source|fixed)_frame (?:does not exist|[-:] frame does not exist)",
    re.IGNORECASE,
)


def _adjacency(ctx: RuleContext) -> dict[str, set[str]]:
    neighbors: dict[str, set[str]] = defaultdict(set)
    for frame in ctx.snapshot.tf.frames:
        edges = neighbors[frame.id]
        if frame.parent:
            edges.add(frame.parent)
            neighbors[frame.parent].add(frame.id)
    return dict(neighbors)


def _disconnected(rule: Rule, ctx: RuleContext) -> list[Finding]:
    neighbors = _adjacency(ctx)
    relevant = set(ctx.settings.root_frames) | ctx.header_frame_topics.keys()
    seen: set[str] = set()
    groups = []
    for frame in sorted(neighbors):
        if frame in seen:
            continue
        pending = [frame]
        component: set[str] = set()
        while pending:
            current = pending.pop()
            if current not in seen:
                seen.add(current)
                component.add(current)
                pending.extend(neighbors[current] - seen)
        matches = sorted(component & relevant)
        if matches:
            groups.append(matches)
    if len(groups) < 2:
        return []
    evidence: list[JsonValue] = [
        {"relevant_frames": list(group)} for group in sorted(groups)
    ]
    return [
        rule.finding(
            ctx,
            entities=sorted(frame for group in groups for frame in group),
            title="Relevant TF frames are in disconnected trees",
            summary=f"Configured or message-referenced frames span {len(groups)} disconnected components in the observed TF graph.",
            evidence=evidence,
            fix="Identify the intended parent chain and supply the missing transform between components.",
        )
    ]


def _missing_frame(rule: Rule, ctx: RuleContext) -> list[Finding]:
    known = _adjacency(ctx)
    missing = ctx.header_frame_topics
    return [
        rule.finding(
            ctx,
            entities=[frame, *sorted(missing[frame])],
            title=f"Message frame {frame} is missing from TF",
            summary=f"Observed message headers reference {frame}, which is absent from the captured TF frames and parent links.",
            evidence={
                "frame": frame,
                "topics": list(sorted(missing[frame])),
                "observed_frame_count": len(known),
            },
            fix="Verify frame_id spelling and publish the transform chain that includes this frame.",
        )
        for frame in sorted(missing.keys() - known.keys())
    ]


def _frame_entities(frame: TfFrame) -> list[str]:
    return (
        [frame.id, frame.parent]
        if frame.parent and frame.parent != frame.id
        else [frame.id]
    )


def _stale_frame(rule: Rule, ctx: RuleContext) -> list[Finding]:
    findings = []
    for frame in sorted(ctx.snapshot.tf.frames, key=lambda item: item.id):
        if frame.is_static or frame.age_ms is None or not frame.rate_hz:
            continue
        threshold = max(
            ctx.settings.stale_transform_ms,
            1000 * ctx.settings.stale_transform_periods / frame.rate_hz,
        )
        if frame.age_ms <= threshold:
            continue
        findings.append(
            rule.finding(
                ctx,
                entities=_frame_entities(frame),
                title=f"Dynamic transform to {frame.id} is stale",
                summary=f"The latest dynamic transform to {frame.id} is {frame.age_ms:g} ms old, beyond its {threshold:g} ms threshold.",
                evidence={
                    "child": frame.id,
                    "parent": frame.parent,
                    "age_ms": frame.age_ms,
                    "rate_hz": frame.rate_hz,
                    "threshold_ms": threshold,
                },
                fix="Check the transform producer, update rate and use_sim_time settings before altering tolerances.",
                severity="error" if frame.id in ctx.settings.required_frames else None,
            )
        )
    return findings


def _conflicting_parents(rule: Rule, ctx: RuleContext) -> list[Finding]:
    findings = []
    for frame in sorted(ctx.snapshot.tf.frames, key=lambda item: item.id):
        parents = sorted(
            {
                parent
                for parent in (*frame.conflicts, frame.parent)
                if parent is not None
            }
        )
        if len(parents) < 2:
            continue
        findings.append(
            rule.finding(
                ctx,
                entities=[frame.id, *parents],
                title=f"Multiple TF parents observed for {frame.id}",
                summary=f"Observed transforms assigned {len(parents)} distinct parents to {frame.id}. The observations alone do not identify the broadcaster.",
                evidence={"child": frame.id, "parents": list(parents)},
                fix="Check launch files and transform broadcasters, then ensure one parent is assigned to the child frame.",
            )
        )
    return findings


def _declared_tolerances(ctx: RuleContext, frame: TfFrame) -> list[JsonValue]:
    if not frame.parent or frame.is_static or not frame.observed_topics:
        return []
    topics = set(frame.observed_topics)
    candidates: list[JsonValue] = []
    for node in sorted(ctx.snapshot.nodes, key=lambda item: item.fqn):
        if not any(
            endpoint.kind == "pub"
            and endpoint.type == "tf2_msgs/msg/TFMessage"
            and endpoint.topic in topics
            for endpoint in node.endpoints
        ):
            continue
        parameters = {item.name: item.value for item in node.parameters}
        tolerance = parameters.get("transform_tolerance")
        if (
            len(parameters) != len(node.parameters)
            or parameters.get("global_frame_id") != frame.parent
            or parameters.get("odom_frame_id") != frame.id
            or isinstance(tolerance, bool)
            or not isinstance(tolerance, int | float)
            or not 0 < tolerance <= float_info.max / 1000
        ):
            continue
        candidates.append(
            {"candidate_node": node.fqn, "tolerance_ms": 1000.0 * tolerance}
        )
    return candidates


def _future_frame(rule: Rule, ctx: RuleContext) -> list[Finding]:
    findings = []
    for frame in sorted(ctx.snapshot.tf.frames, key=lambda item: item.id):
        if frame.age_ms is None or -frame.age_ms <= ctx.settings.future_transform_ms:
            continue
        evidence: dict[str, JsonValue] = {
            "child": frame.id,
            "parent": frame.parent,
            "ahead_ms": -frame.age_ms,
            "threshold_ms": ctx.settings.future_transform_ms,
        }
        fix = "Compare sender and observer clock settings and verify how the broadcaster sets the transform stamp."
        if candidates := _declared_tolerances(ctx, frame):
            evidence["declared_transform_tolerances"] = candidates
            fix += " Check whether a matching publisher applies its declared transform tolerance."
        findings.append(
            rule.finding(
                ctx,
                entities=_frame_entities(frame),
                title=f"Transform to {frame.id} is stamped in the future",
                summary=f"The observer measured the transform to {frame.id} at {-frame.age_ms:g} ms ahead of its comparable clock.",
                evidence=evidence,
                fix=fix,
            )
        )
    return findings


def _wrong_tf_topic(rule: Rule, ctx: RuleContext) -> list[Finding]:
    findings = []
    for frame in sorted(ctx.snapshot.tf.frames, key=lambda item: item.id):
        configured_static = frame.id in ctx.settings.static_frames
        is_static = configured_static or frame.is_static
        expected = "/tf_static" if is_static else "/tf"
        wrong = "/tf" if is_static else "/tf_static"
        if wrong not in frame.observed_topics:
            continue
        classification = "static" if is_static else "dynamic"
        findings.append(
            rule.finding(
                ctx,
                entities=[frame.id, wrong],
                title=f"{classification.capitalize()} transform to {frame.id} on {wrong}",
                summary=f"The transform to {frame.id} is classified as {classification}, and a transform for this child was observed on {wrong}.",
                evidence={
                    "child": frame.id,
                    "classification": classification,
                    "classification_source": "configured"
                    if configured_static
                    else "observation",
                    "expected_topic": expected,
                    "observed_topics": list(sorted(set(frame.observed_topics))),
                },
                fix="Verify the frame's expected motion and use the appropriate static or dynamic transform broadcaster.",
                confidence=0.8,
            )
        )
    return findings


def _cycles(rule: Rule, ctx: RuleContext) -> list[Finding]:
    parents = {
        frame.id: frame.parent for frame in ctx.snapshot.tf.frames if frame.parent
    }
    finished: set[str] = set()
    cycles: list[list[str]] = []
    for start in sorted(parents):
        path: list[str] = []
        positions: dict[str, int] = {}
        current: str | None = start
        while current is not None and current not in finished:
            if current in positions:
                cycle = path[positions[current] :]
                pivot = cycle.index(min(cycle))
                cycles.append(cycle[pivot:] + cycle[:pivot])
                break
            positions[current] = len(path)
            path.append(current)
            current = parents.get(current)
        finished.update(path)
    return [
        rule.finding(
            ctx,
            entities=cycle,
            title=f"Cycle in TF through {cycle[0]}",
            summary=f"Following the observed parent links returns to {cycle[0]}, forming a cycle.",
            evidence={"cycle": [*cycle, cycle[0]]},
            fix="Correct the erroneous frame parent so the transform graph is a tree.",
        )
        for cycle in sorted(cycles)
    ]


def _tf_traffic(rule: Rule, ctx: RuleContext) -> list[Finding]:
    measured = ctx.stats.get("/tf")
    if measured is None:
        return []
    comparable = [
        stats.bw_bytes_s
        for stats in ctx.stats.values()
        if stats.window_s == measured.window_s and stats.bw_bytes_s > 0
    ]
    total = sum(comparable)
    share = measured.bw_bytes_s / total if len(comparable) > 1 else None
    limit = ctx.settings.tf_rate_limit_hz
    share_limit = ctx.settings.tf_bandwidth_share
    if (measured.hz_avg or 0) <= limit and (share or 0) <= share_limit:
        return []
    return [
        rule.finding(
            ctx,
            entities=["/tf"],
            title="High dynamic transform traffic",
            summary="Measured /tf traffic exceeds the configured rate or its share of comparable observed topic bandwidth.",
            evidence={
                "measured_hz": measured.hz_avg,
                "rate_limit_hz": limit,
                "bytes_per_s": measured.bw_bytes_s,
                "share": share,
                "share_limit": share_limit,
                "window_s": measured.window_s,
            },
            fix="Check active transform consumers and reduce redundant dynamic transform publication where latency requirements allow.",
        )
    ]


def _lookup_failures(rule: Rule, ctx: RuleContext) -> list[Finding]:
    until = ctx.snapshot.ts
    since = until - timedelta(seconds=ctx.settings.log_signature_window_s)
    latest: dict[
        tuple[str, tuple[str, ...], str], tuple[LogEntry, dict[str, JsonValue]]
    ] = {}
    for entry in ctx.snapshot.logs:
        if not since < entry.ts <= until or entry.level not in {
            "warning",
            "error",
            "fatal",
        }:
            continue
        message = entry.message[:2048]
        frame_match = _LOOKUP_FRAMES.search(message)
        timed = _EXTRAPOLATION.search(message) or _SINGLE_TIME_EXTRAPOLATION.search(
            message
        )
        missing = _UNKNOWN_FRAME.search(message)
        if timed:
            frames = frame_match.groups() if frame_match else ()
            requested = timed["requested"]
            available = timed["available"]
            delta = Decimal(requested) - Decimal(available)
            direction = timed.groupdict().get("direction")
            if direction is None:
                direction = (
                    "future" if delta > 0 else "past" if delta < 0 else "unknown"
                )
            reason = f"extrapolation_{direction.lower()}"
            evidence: dict[str, JsonValue] = {
                "requested_seconds": requested,
                "available_seconds": available,
                "requested_minus_available_ms": str(delta * 1000),
            }
        elif missing:
            reason = "unknown_frame"
            frames = missing.groups()
            evidence = {}
        else:
            continue
        key = (entry.node, frames, reason)
        if key not in latest or latest[key][0].ts < entry.ts:
            latest[key] = entry, evidence
    return [
        rule.finding(
            ctx,
            entities=list(dict.fromkeys((node, *frames))),
            title=f"TF lookup failure reported by {node}",
            summary="The observed ROS log reports extrapolation or an unknown lookup frame.",
            evidence={
                **payload,
                "frames": list(frames),
                "reason": reason,
                "message": entry.message[:1024],
                "ts": entry.ts.isoformat(),
            },
            evidence_kind="log",
            detail_key=reason,
            fix="Check the requested frame chain and compare the logged request time with the available transform time.",
            code_refs=[entry.source_anchor] if entry.source_anchor else [],
        )
        for (node, frames, reason), (entry, payload) in sorted(latest.items())
    ]


def _prefix_drift(rule: Rule, ctx: RuleContext, frames: list[str]) -> Iterator[Finding]:
    requested = ctx.settings.required_frames | ctx.header_frame_topics.keys()
    if not requested:
        return
    expected_by_leaf: dict[str, list[str]] = defaultdict(list)
    observed_by_leaf: dict[str, list[str]] = defaultdict(list)
    for names, grouped in ((requested, expected_by_leaf), (frames, observed_by_leaf)):
        for name in names:
            if all(name.split("/")):
                grouped[name.rsplit("/", 1)[-1]].append(name)

    for leaf, expected in sorted(expected_by_leaf.items()):
        candidates = observed_by_leaf.get(leaf, [])
        if len(expected) != 1 or len(candidates) != 1 or expected == candidates:
            continue
        (missing,) = expected
        (observed,) = candidates
        header_topics: list[JsonValue] = list(
            sorted(ctx.header_frame_topics.get(missing, ()))
        )
        yield rule.finding(
            ctx,
            entities=[missing, observed],
            title="Possible TF frame prefix mismatch",
            summary=f"The requested TF frame {missing!r} is absent. The observed frame {observed!r} has the same final name under a different prefix.",
            evidence={
                "reason": "prefix_drift",
                "expected_frame": missing,
                "observed_frame": observed,
                "header_topics": header_topics,
                "configured_frame": missing in ctx.settings.required_frames,
            },
            fix="Compare the intended robot namespace with the frame IDs in transforms and message headers before changing either.",
            confidence=0.7,
        )


def _frame_names(rule: Rule, ctx: RuleContext) -> list[Finding]:
    frames = sorted(_adjacency(ctx))
    by_spelling: dict[str, list[str]] = defaultdict(list)
    findings = []
    for frame in frames:
        by_spelling[frame.casefold()].append(frame)
        if frame.startswith("/"):
            findings.append(
                rule.finding(
                    ctx,
                    entities=[frame],
                    title=f"TF frame {frame} starts with a slash",
                    summary="TF2 expects frame identifiers without a leading slash.",
                    evidence={"frame": frame, "reason": "leading_slash"},
                    fix="Use the same frame identifier without a leading slash in transforms and lookup requests.",
                )
            )
    for variants in by_spelling.values():
        if len(variants) > 1:
            findings.append(
                rule.finding(
                    ctx,
                    entities=variants,
                    title="TF frames differ only in capitalization",
                    summary="The observed graph includes case variants of one frame spelling. TF2 treats them as distinct identifiers.",
                    evidence={"frames": list(variants), "reason": "case_variants"},
                    fix="Check whether the frames are intended to represent one coordinate frame and align the broadcasters and consumers if so.",
                    confidence=0.9,
                )
            )
    findings.extend(_prefix_drift(rule, ctx, frames))
    return findings


TF_RULES = (
    Rule("TF-001", "tf", "error", ("LIVE",), _disconnected),
    Rule("TF-002", "tf", "error", ("LIVE",), _missing_frame),
    Rule("TF-003", "tf", "warning", ("LIVE",), _stale_frame),
    Rule("TF-004", "tf", "error", ("LIVE",), _conflicting_parents),
    Rule("TF-005", "tf", "warning", ("LIVE",), _future_frame),
    Rule("TF-006", "tf", "warning", ("LIVE",), _wrong_tf_topic),
    Rule("TF-007", "tf", "error", ("LIVE",), _cycles),
    Rule("TF-008", "tf", "warning", ("LOG",), _lookup_failures),
    Rule("TF-009", "tf", "info", ("LIVE",), _tf_traffic),
    Rule("TF-010", "tf", "warning", ("LIVE",), _frame_names),
)
