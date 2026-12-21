"""Compile versioned measurement thresholds to the standard pure rule API."""

from typing import Literal

from pydantic import ConfigDict, Field, field_validator, model_validator

from lens_core.models import Contract, Finding, Severity
from lens_core.rules.context import RuleContext
from lens_core.rules.contract import Rule

_TOPIC_METRICS = {
    "topic_rate_hz": "hz_avg",
    "topic_jitter_cv": "jitter_cv",
    "topic_bytes_per_second": "bw_bytes_s",
}
_OBSERVER_METRICS = {
    "observer_cpu_percent": "cpu_percent",
    "observer_rss_bytes": "memory_bytes",
    "observer_bytes_per_second": "bandwidth_bytes_s",
}


class ThresholdRule(Contract):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    version: Literal[1]
    id: str = Field(pattern=r"^CUSTOM-[A-Z][A-Z0-9_-]{0,55}$")
    title: str = Field(min_length=1, max_length=120, pattern=r"^[^\r\n]+$")
    severity: Severity = "warning"
    metric: Literal[
        "topic_rate_hz",
        "topic_jitter_cv",
        "topic_bytes_per_second",
        "observer_cpu_percent",
        "observer_rss_bytes",
        "observer_bytes_per_second",
    ]
    topic: str | None = Field(
        default=None,
        max_length=256,
        pattern=r"^(?:/[A-Za-z_][A-Za-z0-9_]*)+$",
    )
    compare: Literal["above", "below"]
    limit: float = Field(ge=0, le=9_007_199_254_740_991)
    check: str = Field(min_length=1, max_length=320, pattern=r"^[^\r\n]+$")

    @field_validator("version", mode="before")
    @classmethod
    def version_as_integer(cls, value: object) -> object:
        if type(value) is not int:
            raise ValueError("Set the rule format version to the integer 1")
        return value

    @model_validator(mode="after")
    def validate_scope(self) -> "ThresholdRule":
        if (self.metric in _TOPIC_METRICS) != (self.topic is not None):
            raise ValueError("Supply a topic for topic metrics only")
        if not all(
            value.strip() and value.isprintable() for value in (self.title, self.check)
        ):
            raise ValueError("Title and check require printable text")
        return self

    def compile(self) -> Rule:
        return Rule(self.id, "performance", self.severity, ("LIVE",), self.evaluate)

    def evaluate(self, rule: Rule, context: RuleContext) -> list[Finding]:
        window = None
        if self.topic is not None:
            stats = context.stats.get(self.topic)
            if stats is None:
                return []
            observed: int | float | None = getattr(stats, _TOPIC_METRICS[self.metric])
            window = stats.window_s
        else:
            if context.snapshot.monitoring is None:
                return []
            observed = getattr(
                context.snapshot.monitoring, _OBSERVER_METRICS[self.metric]
            )
        if observed is None:
            return []
        exceeded = (
            observed > self.limit if self.compare == "above" else observed < self.limit
        )
        if not exceeded:
            return []
        entity = self.topic or "observer"
        return [
            rule.finding(
                context,
                entities=[entity],
                title=self.title,
                summary=f"{entity} measured {observed:g} for {self.metric}, {self.compare} the configured limit of {self.limit:g}.",
                evidence={
                    "metric": self.metric,
                    "measured": observed,
                    "limit": self.limit,
                    "compare": self.compare,
                    "window_s": window,
                },
                fix=self.check,
            )
        ]
