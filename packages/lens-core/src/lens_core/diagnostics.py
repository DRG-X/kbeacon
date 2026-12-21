"""Health scoring and matching endpoint policies on recorded data."""

from collections.abc import Iterable, Mapping

from pydantic import AwareDatetime, Field

from lens_core.models import (
    Category,
    Contract,
    Endpoint,
    Finding,
    ObserverBudget,
    QoS,
    Snapshot,
)
from lens_core.qos_advice import QosAdvice, QosRole, recommend_qos
from lens_core.rules.qos import Compatibility, compare_policies

CATEGORIES: tuple[Category, ...] = (
    "connectivity",
    "time",
    "qos",
    "tf",
    "performance",
    "concurrency",
    "config",
    "network",
)
WEIGHTS = {"critical": 30, "error": 15, "warning": 5, "info": 0}


class HealthReport(Contract):
    source_id: str
    ts: AwareDatetime
    score: int = Field(ge=0, le=100)
    categories: dict[Category, int]
    findings: list[Finding]
    observer_budget: ObserverBudget = Field(default_factory=ObserverBudget)


def health_report(snapshot: Snapshot, findings: Iterable[Finding]) -> HealthReport:
    visible = [finding for finding in findings if finding.status != "resolved"]
    visible.sort(
        key=lambda finding: (-WEIGHTS[finding.severity], finding.rule_id, finding.id)
    )
    scores: dict[Category, int] = dict.fromkeys(CATEGORIES, 100)
    active = [finding for finding in visible if finding.status in {"open", "ack"}]
    for finding in active:
        scores[finding.category] = max(
            0, scores.get(finding.category, 100) - WEIGHTS[finding.severity]
        )
    return HealthReport(
        source_id=snapshot.source_id,
        ts=snapshot.ts,
        score=max(0, 100 - sum(WEIGHTS[finding.severity] for finding in active)),
        categories=scores,
        findings=visible,
    )


class QosPair(Contract):
    publisher: Endpoint
    subscription: Endpoint
    reliability: Compatibility
    durability: Compatibility
    deadline: Compatibility
    liveliness: Compatibility
    liveliness_lease: Compatibility


class QosReport(Contract):
    topic: str
    publishers: list[Endpoint]
    subscriptions: list[Endpoint]
    pairs: list[QosPair]
    advice: QosAdvice | None = None


def qos_report(
    snapshot: Snapshot,
    topic: str,
    *,
    profiles: Mapping[QosRole, QoS] | None = None,
    role: QosRole | None = None,
) -> QosReport | None:
    endpoints = [
        ep for node in snapshot.nodes for ep in node.endpoints if ep.topic == topic
    ]
    observed = next((item for item in snapshot.topics if item.name == topic), None)
    if not endpoints and observed is None:
        return None
    publishers = [ep for ep in endpoints if ep.kind == "pub"]
    subscriptions = [ep for ep in endpoints if ep.kind == "sub"]
    return QosReport(
        topic=topic,
        publishers=publishers,
        subscriptions=subscriptions,
        advice=recommend_qos(
            topic,
            [*(item.type for item in endpoints), *(observed.types if observed else ())],
            profiles,
            role=role,
        )
        if profiles is not None
        else None,
        pairs=[
            QosPair(
                publisher=pub,
                subscription=sub,
                **compare_policies(pub, sub),
            )
            for pub in publishers
            for sub in subscriptions
        ],
    )
