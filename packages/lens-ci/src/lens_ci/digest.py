"""Rank bounded regression evidence through an explicitly configured provider."""

from dataclasses import dataclass
from math import isfinite
from typing import Literal, Protocol

from lens_core.models import Contract
from pydantic import ConfigDict, Field

from lens_ci.models import Comparison
from lens_ci.reporters import finding_message, metric_message


@dataclass(frozen=True)
class DigestFact:
    ref: int
    kind: Literal["health", "finding", "measurement", "flaky"]
    status: str
    values: tuple[float, ...] = ()


class DigestSelection(Contract):
    model_config = ConfigDict(extra="forbid", strict=True)
    refs: tuple[int, ...] = Field(min_length=1, max_length=4)
    cost_microusd: int = Field(ge=0)


class DigestProvider(Protocol):
    maximum_cost_microusd: int

    def rank(self, facts: tuple[DigestFact, ...]) -> DigestSelection: ...


def summarize(
    comparison: Comparison, provider: DigestProvider, *, budget_microusd: int
) -> tuple[str, ...]:
    """Send categorical and numeric facts, then render selected evidence locally."""
    declared_cost = provider.maximum_cost_microusd
    if (
        type(declared_cost) is not int
        or type(budget_microusd) is not int
        or not 0 <= declared_cost <= budget_microusd
    ):
        raise ValueError("Configured provider exceeds the digest cost allowance")

    candidates: list[tuple[DigestFact, str]] = []

    def append(
        kind: Literal["health", "finding", "measurement", "flaky"],
        status: str,
        description: str,
        values: tuple[float, ...] = (),
    ) -> None:
        if len(candidates) < 32 and all(isfinite(value) for value in values):
            candidates.append(
                (DigestFact(len(candidates), kind, status, values), description)
            )

    for finding in comparison.blocking_findings:
        append("finding", finding.severity, finding_message(finding))
    for check in comparison.metrics:
        if check.failed:
            values = (check.baseline, check.limit_pct)
            if check.current is not None:
                values += (check.current,)
            append("measurement", check.reason, metric_message(check), values)
    blocking_ids = {finding.id for finding in comparison.blocking_findings}
    for finding in (*comparison.new_findings, *comparison.escalated_findings):
        if finding.id not in blocking_ids:
            append("finding", finding.severity, finding_message(finding))
    if comparison.health_delta is not None:
        delta = comparison.health_delta
        append(
            "health",
            "changed",
            f"Health score changed by {delta:+.1f} points.",
            (delta,),
        )
    for finding in comparison.resolved_findings:
        append("finding", "resolved", finding_message(finding))
    for node in comparison.flaky_nodes:
        append(
            "flaky",
            "variable",
            f"Observed run-to-run variation for {node.node}.",
            (float(len(node.missing_runs)), float(len(node.rates))),
        )
    if not candidates:
        return ()

    selection = DigestSelection.model_validate(
        provider.rank(tuple(fact for fact, _ in candidates))
    )
    if selection.cost_microusd > declared_cost:
        raise ValueError("Provider reported a digest cost above its declared maximum")
    if len(set(selection.refs)) != len(selection.refs) or any(
        not 0 <= ref < len(candidates) for ref in selection.refs
    ):
        raise ValueError("Provider selected an unknown or duplicate fact")
    return tuple(candidates[ref][1] for ref in selection.refs)
