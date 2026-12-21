"""Compare run reports with deterministic rates, findings and variance checks."""

from collections import defaultdict
from collections.abc import Iterable
from math import isclose, isfinite
from statistics import median

from lens_core.models import Finding, Severity

from lens_ci.capture import measured_median
from lens_ci.models import (
    Comparison,
    FlakyNode,
    FlakyRate,
    Metric,
    MetricCheck,
    MetricReason,
    RunReport,
    Thresholds,
)

FindingKey = tuple[str, tuple[str, ...]]
MetricKey = tuple[Metric, str]
SEVERITY_RANK: dict[Severity, int] = {
    "info": 0,
    "warning": 1,
    "error": 2,
    "critical": 3,
}


def _metric_values(report: RunReport) -> dict[MetricKey, float]:
    measurements: dict[MetricKey, list[float]] = defaultdict(list)
    for run in report.runs:
        for topic, stats in run.topics.items():
            if stats.hz is not None:
                measurements["topic_hz", topic].append(stats.hz)
            if stats.jitter_cv is not None:
                measurements["topic_jitter_cv", topic].append(stats.jitter_cv)
        for pipeline, latency in run.pipelines.items():
            measurements["pipeline_p95_ms", pipeline].append(latency.p95)
        if run.host.cpu_percent is not None:
            measurements["cpu_percent", "host"].append(run.host.cpu_percent)
        if run.host.memory_bytes is not None:
            measurements["memory_bytes", "host"].append(run.host.memory_bytes)
    return {key: median(samples) for key, samples in measurements.items()}


def _exceeds(value: float, limit: float) -> bool:
    return value > limit and not isclose(value, limit, rel_tol=0, abs_tol=1e-9)


def _metric_check(
    key: MetricKey, baseline: float, current: float | None, limit_pct: float
) -> MetricCheck:
    metric, entity = key
    reason: MetricReason = "missing_measurement"
    percentage = None
    if current is not None:
        change = baseline - current if metric == "topic_hz" else current - baseline
        ratio = (
            100 * (change / baseline)
            if baseline
            else (float("inf") if change > 0 else 0)
        )
        reason = (
            "threshold_exceeded" if _exceeds(ratio, limit_pct) else "within_tolerance"
        )
        if isfinite(ratio):
            percentage = ratio
    return MetricCheck(
        metric=metric,
        entity=entity,
        baseline=baseline,
        current=current,
        limit_pct=limit_pct,
        regression_pct=percentage,
        reason=reason,
    )


def _active_findings(findings: Iterable[Finding]) -> dict[FindingKey, Finding]:
    active: dict[FindingKey, Finding] = {}
    for finding in findings:
        if finding.status in {"muted", "resolved"}:
            continue
        key = (finding.rule_id, tuple(sorted(set(finding.entities))))
        previous = active.get(key)
        if (
            previous is None
            or SEVERITY_RANK[finding.severity] > SEVERITY_RANK[previous.severity]
        ):
            active[key] = finding
    return active


def _finding_label(key: FindingKey) -> str:
    rule, entities = key
    return f"{rule} {', '.join(entities)}" if entities else rule


def _flaky_nodes(report: RunReport, rate_spread_limit: float) -> list[FlakyNode]:
    if len(report.runs) < 2:
        return []

    all_nodes = {node for run in report.runs for node in run.nodes}
    run_findings = {run.run_id: _active_findings(run.findings) for run in report.runs}
    results = []
    for node in sorted(all_nodes):
        present = [run for run in report.runs if node in run.nodes]
        missing = [run.run_id for run in report.runs if node not in run.nodes]
        rates: dict[str, dict[str, float]] = defaultdict(dict)
        finding_keys: dict[str, tuple[FindingKey, ...]] = {}
        for run in present:
            metrics = run.nodes[node]
            for topic, hz in metrics.topic_hz.items():
                rates[topic][run.run_id] = hz
            related = {node, *metrics.topic_hz}
            finding_keys[run.run_id] = tuple(
                sorted(
                    key
                    for key in run_findings[run.run_id]
                    if related.intersection(key[1])
                )
            )

        varying = []
        for topic, samples in sorted(rates.items()):
            high, low = max(samples.values()), min(samples.values())
            spread = 100 * ((high - low) / high) if high else 0
            if _exceeds(spread, rate_spread_limit):
                varying.append(
                    FlakyRate(topic=topic, hz_by_run=samples, spread_pct=spread)
                )

        finding_variance = len(set(finding_keys.values())) > 1
        if missing or varying or finding_variance:
            results.append(
                FlakyNode(
                    node=node,
                    present_runs=[run.run_id for run in present],
                    missing_runs=missing,
                    rates=varying,
                    findings_by_run={
                        run: [_finding_label(key) for key in keys]
                        for run, keys in finding_keys.items()
                    }
                    if finding_variance
                    else {},
                )
            )
    return results


def compare_reports(
    baseline: RunReport, current: RunReport, thresholds: Thresholds | None = None
) -> Comparison:
    thresholds = thresholds or Thresholds()
    limits: dict[Metric, float | None] = {
        "topic_hz": thresholds.hz_drop_pct,
        "pipeline_p95_ms": thresholds.latency_p95_growth_pct,
        "topic_jitter_cv": thresholds.jitter_growth_pct,
        "cpu_percent": thresholds.cpu_growth_pct,
        "memory_bytes": thresholds.memory_growth_pct,
    }
    current_metrics = _metric_values(current)
    metrics = []
    for key, value in sorted(_metric_values(baseline).items()):
        limit = limits[key[0]]
        if limit is not None:
            metrics.append(_metric_check(key, value, current_metrics.get(key), limit))

    before = _active_findings(
        finding for run in baseline.runs for finding in run.findings
    )
    after = _active_findings(
        finding for run in current.runs for finding in run.findings
    )
    escalated = [
        key
        for key in sorted(after.keys() & before.keys())
        if SEVERITY_RANK[after[key].severity] > SEVERITY_RANK[before[key].severity]
    ]
    new = [after[key] for key in sorted(after.keys() - before.keys())]
    blocking = [finding for finding in new if SEVERITY_RANK[finding.severity] >= 2]
    blocking.extend(
        after[key]
        for key in escalated
        if SEVERITY_RANK[before[key].severity] < 2 <= SEVERITY_RANK[after[key].severity]
    )
    baseline_health = measured_median(run.health_score for run in baseline.runs)
    current_health = measured_median(run.health_score for run in current.runs)
    return Comparison(
        passed=not any(metric.failed for metric in metrics)
        and len(blocking) <= thresholds.new_error_findings,
        baseline_health=baseline_health,
        current_health=current_health,
        health_delta=(current_health - baseline_health)
        if current_health is not None and baseline_health is not None
        else None,
        metrics=metrics,
        new_findings=new,
        escalated_findings=[after[key] for key in escalated],
        resolved_findings=[before[key] for key in sorted(before.keys() - after.keys())],
        blocking_findings=blocking,
        allowed_new_error_findings=thresholds.new_error_findings,
        flaky_nodes=_flaky_nodes(current, thresholds.flaky_rate_spread_pct),
    )
