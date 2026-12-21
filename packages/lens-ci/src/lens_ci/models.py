"""Portable input and output contracts for scenario regression analysis."""

from typing import Annotated, Literal

from lens_core.models import Contract, Finding, HostState, Latency, Snapshot
from pydantic import ConfigDict, Field, field_validator, model_validator


class TopicMetrics(Contract):
    hz: float | None = Field(default=None, ge=0)
    jitter_cv: float | None = Field(default=None, ge=0)


class NodeMetrics(Contract):
    topic_hz: dict[str, Annotated[float, Field(ge=0)]] = Field(default_factory=dict)


class ScenarioRun(Contract):
    run_id: str = Field(min_length=1)
    nodes: dict[str, NodeMetrics] = Field(default_factory=dict)
    topics: dict[str, TopicMetrics] = Field(default_factory=dict)
    pipelines: dict[str, Latency] = Field(default_factory=dict)
    host: HostState = Field(default_factory=HostState)
    findings: list[Finding] = Field(default_factory=list)
    health_score: float | None = Field(default=None, ge=0, le=100)

    @field_validator("pipelines")
    @classmethod
    def validate_pipeline_quantiles(
        cls, pipelines: dict[str, Latency]
    ) -> dict[str, Latency]:
        for latency in pipelines.values():
            if not 0 <= latency.p50 <= latency.p95 <= latency.p99:
                raise ValueError("pipeline percentiles must be nonnegative and ordered")
        return pipelines


class RunCapture(Contract):
    """Raw, ROS-independent evidence for one scenario run."""

    run_id: str = Field(min_length=1)
    snapshots: list[Snapshot] = Field(min_length=1)
    findings: list[Finding] = Field(default_factory=list)
    health_score: float | None = Field(default=None, ge=0, le=100)
    pipelines: dict[str, Latency] = Field(default_factory=dict)


class RunReport(Contract):
    schema_version: Literal[1] = 1
    runs: list[ScenarioRun] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_run_ids(self) -> "RunReport":
        if len({run.run_id for run in self.runs}) != len(self.runs):
            raise ValueError("run IDs must be unique")
        return self


class Thresholds(Contract):
    model_config = ConfigDict(extra="forbid")

    hz_drop_pct: float = Field(default=15, ge=0, le=100)
    latency_p95_growth_pct: float = Field(default=20, ge=0)
    new_error_findings: int = Field(default=0, ge=0)
    jitter_growth_pct: float | None = Field(default=None, ge=0)
    cpu_growth_pct: float | None = Field(default=None, ge=0)
    memory_growth_pct: float | None = Field(default=None, ge=0)
    flaky_rate_spread_pct: float = Field(default=15, ge=0)


Metric = Literal[
    "topic_hz", "pipeline_p95_ms", "topic_jitter_cv", "cpu_percent", "memory_bytes"
]
MetricReason = Literal["within_tolerance", "threshold_exceeded", "missing_measurement"]


class MetricCheck(Contract):
    metric: Metric
    entity: str
    baseline: float
    current: float | None
    limit_pct: float
    regression_pct: float | None
    reason: MetricReason

    @property
    def failed(self) -> bool:
        return self.reason != "within_tolerance"


class FlakyRate(Contract):
    topic: str
    hz_by_run: dict[str, float]
    spread_pct: float


class FlakyNode(Contract):
    node: str
    present_runs: list[str]
    missing_runs: list[str]
    rates: list[FlakyRate]
    findings_by_run: dict[str, list[str]]


class Comparison(Contract):
    passed: bool
    baseline_health: float | None
    current_health: float | None
    health_delta: float | None
    metrics: list[MetricCheck]
    new_findings: list[Finding]
    escalated_findings: list[Finding]
    resolved_findings: list[Finding]
    blocking_findings: list[Finding]
    allowed_new_error_findings: int
    flaky_nodes: list[FlakyNode]
