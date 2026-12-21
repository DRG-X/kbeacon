"""Match local knowledge signatures and identify concentrated log traffic."""

from collections import defaultdict
from datetime import timedelta
from typing import Literal

from pydantic import JsonValue

from lens_core.models import Finding, LogEntry, Severity
from lens_core.rules.context import LogSignature, RuleContext
from lens_core.rules.contract import Rule

_LEVELS: dict[
    Literal["debug", "info", "warning", "error", "fatal", "unknown"], Severity
] = {
    "debug": "info",
    "info": "info",
    "warning": "warning",
    "error": "error",
    "fatal": "critical",
    "unknown": "info",
}


def _in_window(ctx: RuleContext, seconds: float) -> list[LogEntry]:
    end = ctx.snapshot.ts
    start = end - timedelta(seconds=seconds)
    return [entry for entry in ctx.snapshot.logs if start < entry.ts <= end]


def _matching_signatures(rule: Rule, ctx: RuleContext) -> list[Finding]:
    signatures = [
        signature
        for signature in ctx.log_signatures
        if not signature.distros or ctx.snapshot.ros_distro in signature.distros
    ]
    latest: dict[tuple[str, str], tuple[LogEntry, LogSignature]] = {}
    for entry in _in_window(ctx, ctx.settings.log_signature_window_s):
        for signature in signatures:
            key = (signature.id, entry.node)
            match = latest.get(key)
            if (match is None or entry.ts > match[0].ts) and signature.compiled.search(
                entry.message[:2048]
            ):
                latest[key] = (entry, signature)
    return [
        rule.finding(
            ctx,
            entities=[entry.node],
            title=f"Known ROS log signature on {entry.node}",
            summary=signature.explanation,
            evidence={
                "entry_id": signature.id,
                "node": entry.node,
                "ts": entry.ts.isoformat(),
                "level": entry.level,
                "message": entry.message[:1024],
            },
            fix=signature.fix,
            severity=signature.severity or _LEVELS[entry.level],
            evidence_kind="log",
            detail_key=signature.id,
            code_refs=[entry.source_anchor] if entry.source_anchor else [],
        )
        for entry, signature in (latest[key] for key in sorted(latest))
    ]


def _log_storm(rule: Rule, ctx: RuleContext) -> list[Finding]:
    seconds = ctx.settings.log_window_s
    if seconds <= 0:
        return []
    entries = _in_window(ctx, seconds)
    if not entries:
        return []
    repeated: dict[str, list[LogEntry]] = defaultdict(list)
    for entry in entries:
        repeated[entry.message].append(entry)
    over_rate = len(entries) / seconds > ctx.settings.logs_per_s
    frequent = {
        message: logs
        for message, logs in repeated.items()
        if len(logs) / seconds > ctx.settings.repeated_logs_per_s
    }
    if not over_rate and not frequent:
        return []
    repeated_evidence: list[JsonValue] = [
        {
            "message": message[:1024],
            "count": len(logs),
            "sources": list(sorted({entry.node for entry in logs})),
        }
        for message, logs in sorted(
            frequent.items(), key=lambda item: (-len(item[1]), item[0])
        )
    ]

    entities = sorted(
        {entry.node for entry in entries if over_rate or entry.message in frequent}
    )
    count = len(entries)
    return [
        rule.finding(
            ctx,
            entities=entities,
            title="High-volume or repetitive ROS logs",
            summary=f"The observer received {count} log lines in {seconds:g} seconds, exceeding the total-rate or repeated-message limit.",
            evidence={
                "count": count,
                "lines_per_second": count / seconds,
                "window_s": seconds,
                "rate_limit": ctx.settings.logs_per_s,
                "repeat_limit": ctx.settings.repeated_logs_per_s,
                "repeated_messages": repeated_evidence,
            },
            fix="Investigate the listed emitters. Correct the recurring condition or throttle repeated logs when appropriate.",
            evidence_kind="log",
        )
    ]


def _node_disappeared(rule: Rule, ctx: RuleContext) -> list[Finding]:
    if not ctx.snapshot.nodes or not ctx.snapshot.observations.disappeared_since:
        return []
    visible = {node.fqn for node in ctx.snapshot.nodes}
    earliest = ctx.snapshot.ts - timedelta(seconds=ctx.settings.log_signature_window_s)
    absent = {
        name: time
        for name, time in ctx.snapshot.observations.disappeared_since.items()
        if name not in visible and earliest <= time <= ctx.snapshot.ts
    }
    recent: dict[str, LogEntry] = {}
    window = timedelta(seconds=ctx.settings.node_exit_error_window_s)
    for entry in ctx.snapshot.logs:
        missing = absent.get(entry.node)
        if (
            entry.level in {"error", "fatal"}
            and missing is not None
            and missing - window <= entry.ts <= missing
            and (entry.node not in recent or entry.ts > recent[entry.node].ts)
        ):
            recent[entry.node] = entry
    return [
        rule.finding(
            ctx,
            entities=[node],
            title=f"{node} left the observed graph after an error",
            summary="The observer stopped seeing the node shortly after its ROS error log while other previously observed nodes stayed visible. Check the process exit status and discovery before diagnosing a crash.",
            evidence={
                "node": node,
                "disappeared_at": absent[node].isoformat(),
                "log_at": entry.ts.isoformat(),
                "level": entry.level,
                "message": entry.message[:1024],
            },
            evidence_kind="log",
            fix="Review the last process logs and exit status and confirm that peer discovery is intact.",
            confidence=0.85,
            code_refs=[entry.source_anchor] if entry.source_anchor else [],
        )
        for node, entry in sorted(recent.items())
    ]


LOG_RULES = (
    Rule("LOG-001", "logs", "info", ("LOG",), _matching_signatures),
    Rule("LOG-002", "logs", "warning", ("LOG",), _log_storm),
    Rule("LOG-003", "logs", "error", ("LIVE", "LOG"), _node_disappeared),
)
