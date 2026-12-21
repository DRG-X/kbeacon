"""Rules for measured topic rate, inter-arrival jitter and bandwidth."""

from collections import Counter, defaultdict
from math import isfinite

from lens_core.models import Finding
from lens_core.rules.context import RuleContext
from lens_core.rules.contract import Rule


def _rate_drop(rule: Rule, ctx: RuleContext) -> list[Finding]:
    findings = []
    for topic, stats in ctx.stats.items():
        configured = ctx.settings.expected_rates.get(topic)
        reference = (
            configured
            if configured is not None
            else ctx.settings.learned_rates.get(topic)
        )
        if reference is None or reference <= 0 or stats.hz_avg is None:
            continue
        limit = reference * (1 - ctx.settings.rate_drop_fraction)
        if stats.hz_avg >= limit:
            continue
        source = "configured" if configured is not None else "learned"
        findings.append(
            rule.finding(
                ctx,
                entities=[topic],
                title=f"Lower than expected message rate on {topic}",
                summary=f"The measured rate on {topic} is {stats.hz_avg:g} Hz, below the {source} reference of {reference:g} Hz by more than {100 * ctx.settings.rate_drop_fraction:g}%.",
                evidence={
                    "topic": topic,
                    "measured_hz": stats.hz_avg,
                    "expected_hz": reference,
                    "limit_hz": limit,
                    "baseline": source,
                    "window_s": stats.window_s,
                },
                fix="Check upstream publisher frequency, available CPU and transport QoS.",
            )
        )
    return findings


def _high_jitter(rule: Rule, ctx: RuleContext) -> list[Finding]:
    findings = []
    for topic, stats in ctx.stats.items():
        periodic = (
            topic in ctx.settings.periodic_topics
            or topic in ctx.settings.expected_rates
            or stats.periodic is True
        )
        if (
            not periodic
            or stats.msg_count < 3
            or stats.jitter_cv is None
            or stats.jitter_cv <= ctx.settings.jitter_cv
        ):
            continue
        findings.append(
            rule.finding(
                ctx,
                entities=[topic],
                title=f"Irregular message arrivals on {topic}",
                summary=f"Inter-arrival variation on periodic topic {topic} is {stats.jitter_cv:g}, above the configured threshold of {ctx.settings.jitter_cv:g}.",
                evidence={
                    "topic": topic,
                    "jitter_cv": stats.jitter_cv,
                    "threshold_cv": ctx.settings.jitter_cv,
                    "message_count": stats.msg_count,
                    "window_s": stats.window_s,
                },
                fix="Measure callback and executor timing, then isolate work that delays the publisher.",
            )
        )
    return findings


def _timer_rate(rule: Rule, ctx: RuleContext) -> list[Finding]:
    findings: list[Finding] = []
    fraction = ctx.settings.timer_rate_fraction
    if not 0 < fraction <= 1:
        return findings
    for expected in ctx.settings.timer_rates:
        if not isfinite(expected.period_s) or expected.period_s <= 0:
            continue
        stats = ctx.stats.get(expected.topic)
        publishers = ctx.publishers.get(expected.topic, [])
        if (
            len(publishers) != 1
            or publishers[0].node_fqn != expected.node
            or publishers[0].type != expected.message_type
            or expected.node not in ctx.snapshot.clock.system_time_nodes
            or expected.node in ctx.snapshot.clock.sim_time_nodes
            or stats is None
            or stats.hz_avg is None
            or stats.window_s < max(5, 5 * expected.period_s)
            or stats.msg_count < 5
            or stats.last_msg_age_ms is None
            or stats.last_msg_age_ms > max(1000, 5000 * expected.period_s)
        ):
            continue
        reference_hz = 1 / expected.period_s
        if not isfinite(reference_hz) or stats.hz_avg >= reference_hz * fraction:
            continue
        findings.append(
            rule.finding(
                ctx,
                entities=[expected.node, expected.topic],
                title=f"Publisher rate below its declared timer cadence on {expected.topic}",
                summary=f"The matched publisher delivered {stats.hz_avg:g} Hz against a declared {expected.period_s:g}-second timer. Callback overrun is one possible cause.",
                evidence={
                    "period_s": expected.period_s,
                    "expected_hz": reference_hz,
                    "measured_hz": stats.hz_avg,
                    "rate_fraction_limit": fraction,
                    "window_s": stats.window_s,
                    "message_count": stats.msg_count,
                },
                fix="Measure the timer callback and executor before changing its period or moving work off the callback.",
                confidence=0.75,
                code_refs=[expected.source],
            )
        )
    return findings


def _bandwidth(rule: Rule, ctx: RuleContext) -> list[Finding]:
    totals: dict[float, float] = defaultdict(float)
    counts: Counter[float] = Counter()
    for stats in ctx.stats.values():
        totals[stats.window_s] += stats.bw_bytes_s
        counts[stats.window_s] += stats.bw_bytes_s > 0
    findings = []
    for topic, stats in ctx.stats.items():
        total = totals[stats.window_s]
        share = stats.bw_bytes_s / total if total else 0
        absolute_limit = ctx.settings.max_topic_bandwidth_bytes_s
        over_limit = absolute_limit is not None and stats.bw_bytes_s > absolute_limit
        high_share = counts[stats.window_s] > 1 and share > ctx.settings.bandwidth_share
        if not over_limit and not high_share:
            continue
        findings.append(
            rule.finding(
                ctx,
                entities=[topic],
                title=f"High observed bandwidth on {topic}",
                summary=f"{topic} accounts for {stats.bw_bytes_s:g} bytes per second and {share:.1%} of measured traffic in comparable windows.",
                evidence={
                    "topic": topic,
                    "bytes_per_s": stats.bw_bytes_s,
                    "total_bytes_per_s": total,
                    "share": share,
                    "share_limit": ctx.settings.bandwidth_share,
                    "absolute_limit_bytes_per_s": absolute_limit,
                    "window_s": stats.window_s,
                },
                fix="Check whether downstream consumers need the current rate and payload size. Consider compression, downsampling or composition.",
            )
        )
    return findings


def _sampling_paused(rule: Rule, ctx: RuleContext) -> list[Finding]:
    monitoring = ctx.snapshot.monitoring
    if monitoring is None:
        return []
    return [
        rule.finding(
            ctx,
            entities=[topic],
            title=f"Observer paused sampling on {topic}",
            summary=f"RosLens moved {topic} to on-demand sampling after exceeding its observer resource budget. Topic discovery remains available.",
            evidence={"topic": topic, "monitor_mode": "on_demand"},
            fix="Review observer CPU, memory and bandwidth before re-enabling this topic.",
        )
        for topic in sorted(set(monitoring.demoted_topics))
    ]


def _sustained_node_cpu(rule: Rule, ctx: RuleContext) -> list[Finding]:
    findings = []
    counts = Counter(node.fqn for node in ctx.snapshot.nodes)
    threshold = ctx.settings.node_cpu_percent
    duration = ctx.settings.node_cpu_min_seconds
    for node in ctx.snapshot.nodes:
        if (
            counts[node.fqn] != 1
            or node.pid is None
            or node.pid_confidence is None
            or node.pid_confidence < 0.9
            or node.cpu_percent is None
            or node.cpu_percent <= threshold
            or not node.cpu_samples
        ):
            continue
        over_seconds = 0.0
        intervals = 0
        for sample in reversed(node.cpu_samples):
            if sample.cpu_percent <= threshold:
                break
            over_seconds += sample.interval_s
            intervals += 1
        if over_seconds < duration:
            continue
        findings.append(
            rule.finding(
                ctx,
                entities=[node.fqn],
                title=f"Sustained CPU use on {node.fqn}",
                summary=f"The process mapped to {node.fqn} averaged above {threshold:g}% of one core in every measured interval over {over_seconds:.1f} seconds.",
                evidence={
                    "pid": node.pid,
                    "cpu_percent": node.cpu_percent,
                    "threshold_percent": threshold,
                    "observed_seconds": over_seconds,
                    "intervals": intervals,
                },
                fix="Profile callbacks and executor work in the mapped process.",
                confidence=node.pid_confidence,
            )
        )
    return findings


def _host_pressure(rule: Rule, ctx: RuleContext) -> list[Finding]:
    host = ctx.snapshot.host
    used, total = host.memory_bytes, host.memory_total_bytes
    usage = 100 * used / total if total and used is not None and used <= total else None
    threshold = ctx.settings.host_memory_max_percent
    reasons = []
    if usage is not None and usage > threshold:
        reasons.append(f"{usage:.1f}% memory used")
    if (
        host.swap_used_bytes
        and host.swap_total_bytes
        and host.swap_used_bytes <= host.swap_total_bytes
    ):
        reasons.append("swap in use")
    findings = []
    if reasons:
        findings.append(
            rule.finding(
                ctx,
                entities=["host"],
                title="Observed host memory pressure",
                summary=f"Linux memory counters show {', '.join(reasons)}.",
                evidence={
                    "memory_used_bytes": used,
                    "memory_total_bytes": total,
                    "memory_percent": usage,
                    "memory_threshold_percent": threshold,
                    "swap_used_bytes": host.swap_used_bytes,
                    "swap_total_bytes": host.swap_total_bytes,
                },
                fix="Review memory usage and swap activity on the observed host.",
            )
        )
    quota = host.observer_cpu_quota_cores
    periods = host.observer_cpu_throttled_periods
    if quota is not None and periods:
        findings.append(
            rule.finding(
                ctx,
                entities=["observer cgroup"],
                title="Observer CPU quota throttled its cgroup",
                summary=f"The observer's cgroup reached its {quota:g}-core CPU quota in {periods} scheduling periods since the previous sample.",
                evidence={
                    "cpu_quota_cores": quota,
                    "throttled_periods": periods,
                    "scope": "observer cgroup",
                },
                fix="Review CPU demand and the quota of the cgroup running the observer.",
            )
        )
    if host.thermal_throttled_cpus:
        findings.append(
            rule.finding(
                ctx,
                entities=["host CPU"],
                title="CPU thermal throttling observed",
                summary="Linux reported new thermal throttle events for the listed logical CPUs.",
                evidence={"logical_cpus": list(host.thermal_throttled_cpus)},
                fix="Review cooling and CPU load on the observed host.",
            )
        )
    return findings


TIMER_RATE_RULE = Rule(
    "PERF-003", "performance", "warning", ("LIVE", "CODE"), _timer_rate
)


PERF_RULES = (
    Rule("PERF-001", "performance", "warning", ("LIVE",), _rate_drop),
    Rule("PERF-002", "performance", "warning", ("LIVE",), _high_jitter),
    TIMER_RATE_RULE,
    Rule("PERF-004", "performance", "info", ("LIVE",), _bandwidth),
    Rule("PERF-006", "performance", "warning", ("LIVE",), _sustained_node_cpu),
    Rule("PERF-007", "performance", "warning", ("LIVE",), _host_pressure),
    Rule("PERF-008", "performance", "info", ("LIVE",), _sampling_paused),
)
