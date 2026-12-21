"""Reduce samples to scenario metrics while retaining canonical findings."""

from collections import defaultdict
from collections.abc import Iterable, Mapping
from statistics import median

from lens_core.diagnostics import health_report
from lens_core.models import Finding, HostState, Latency, Snapshot
from lens_core.rules import Rule, evaluate_snapshot
from lens_core.rules.context import RuleConfig, RuleContext

from lens_ci.models import NodeMetrics, ScenarioRun, TopicMetrics


def measured_median(samples: Iterable[float | None]) -> float | None:
    measured = [sample for sample in samples if sample is not None]
    return median(measured) if measured else None


def report_from_snapshots(
    run_id: str,
    snapshots: Iterable[Snapshot],
    *,
    findings: Iterable[Finding] | None = None,
    health_score: float | None = None,
    pipelines: Mapping[str, Latency] | None = None,
    extra_rules: tuple[Rule, ...] = (),
) -> ScenarioRun:
    samples = list(snapshots)
    if not samples:
        raise ValueError("the scenario needs at least one snapshot")

    topic_rates: dict[str, list[float]] = defaultdict(list)
    topic_jitter: dict[str, list[float]] = defaultdict(list)
    node_rates: dict[str, dict[str, list[float]]] = {}
    observed_topics: set[str] = set()
    for snapshot in samples:
        publishers: dict[str, set[str]] = defaultdict(set)
        for node in snapshot.nodes:
            node_rates.setdefault(node.fqn, defaultdict(list))
            for endpoint in node.endpoints:
                if endpoint.kind == "pub":
                    publishers[endpoint.topic].add(node.fqn)

        for topic in snapshot.topics:
            observed_topics.add(topic.name)
            if topic.stats is None:
                continue
            if topic.stats.hz_avg is not None:
                topic_rates[topic.name].append(topic.stats.hz_avg)
                if len(publishers[topic.name]) == 1:
                    owner = next(iter(publishers[topic.name]))
                    node_rates[owner][topic.name].append(topic.stats.hz_avg)
            if topic.stats.jitter_cv is not None:
                topic_jitter[topic.name].append(topic.stats.jitter_cv)

    memory = measured_median(snapshot.host.memory_bytes for snapshot in samples)
    if findings is None:
        reported = list(
            {
                finding.id: finding
                for snapshot in sorted(samples, key=lambda item: item.ts)
                for finding in evaluate_snapshot(snapshot)
            }.values()
        )
    else:
        reported = list(findings)
    if extra_rules:
        custom_ids = {rule.id for rule in extra_rules}
        reported = [
            finding for finding in reported if finding.rule_id not in custom_ids
        ]
        observed: dict[str, Finding] = {}
        settings = RuleConfig()
        for snapshot in samples:
            context = RuleContext(snapshot, settings)
            for rule in extra_rules:
                for finding in rule.evaluate(context):
                    previous = observed.get(finding.id)
                    if previous is None or finding.last_seen >= previous.last_seen:
                        observed[finding.id] = finding
        reported.extend(observed.values())
    return ScenarioRun(
        run_id=run_id,
        topics={
            name: TopicMetrics(
                hz=measured_median(topic_rates[name]),
                jitter_cv=measured_median(topic_jitter[name]),
            )
            for name in sorted(observed_topics)
        },
        nodes={
            node: NodeMetrics(
                topic_hz={
                    topic: median(rates) for topic, rates in sorted(topics.items())
                }
            )
            for node, topics in sorted(node_rates.items())
        },
        host=HostState(
            cpu_percent=measured_median(
                snapshot.host.cpu_percent for snapshot in samples
            ),
            memory_bytes=None if memory is None else round(memory),
        ),
        findings=reported,
        health_score=health_score
        if health_score is not None
        else health_report(samples[-1], reported).score,
        pipelines=dict(pipelines or {}),
    )
