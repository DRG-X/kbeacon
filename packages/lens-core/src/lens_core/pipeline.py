"""Build latency waterfalls from explicitly correlated stage events."""

from collections import defaultdict
from collections.abc import Iterable
from decimal import Decimal
from statistics import quantiles
from typing import Annotated, Literal

from pydantic import Field, field_validator

from lens_core.models import Contract, Latency

StageName = Annotated[str, Field(min_length=1)]
TransitionIssue = Literal[
    "missing_stage",
    "duplicate_stage",
    "mixed_clock_domains",
    "out_of_order",
    "uncertain_timestamp_order",
]
BudgetStatus = Literal[
    "unconfigured", "unmeasured", "within_budget", "over_budget", "uncertain"
]


class PipelineSpec(Contract):
    name: str = Field(min_length=1)
    stages: list[StageName] = Field(min_length=2)
    budget_ms: float | None = Field(default=None, ge=0)

    @field_validator("stages")
    @classmethod
    def validate_unique_stages(cls, stages: list[str]) -> list[str]:
        if len(stages) != len(set(stages)):
            raise ValueError("pipeline stage names must be unique")
        return stages


class PipelineEvent(Contract):
    correlation_id: str = Field(min_length=1)
    stage: StageName
    timestamp_ns: int = Field(ge=-(1 << 63), lt=1 << 64)
    clock_domain: str = Field(min_length=1)
    uncertainty_ns: int = Field(default=0, ge=0, lt=1 << 64)


class PipelineCapture(Contract):
    spec: PipelineSpec
    events: list[PipelineEvent] = Field(max_length=100_000)


class DurationMeasurement(Contract):
    clock_domain: str
    start_timestamp_ns: int
    end_timestamp_ns: int
    elapsed_ms: float
    lower_ms: float
    upper_ms: float
    uncertainty_ns: str = Field(default="0", pattern=r"^[0-9]{1,20}$")


class Transition(Contract):
    from_stage: str
    to_stage: str
    measurement: DurationMeasurement | None
    issue: TransitionIssue | None


class PipelineTrace(Contract):
    correlation_id: str
    transitions: list[Transition]
    missing_stages: list[str]
    duplicate_stages: list[str]
    end_to_end: DurationMeasurement | None
    completion_timestamp_ns: int | None
    budget_status: BudgetStatus


class LatencySummary(Contract):
    sample_count: int
    latency_ms: Latency | None = None
    lower_ms: Latency | None = None
    upper_ms: Latency | None = None


class WaterfallStage(Contract):
    from_stage: str
    to_stage: str
    timing: LatencySummary


class PipelineBudgetAlert(Contract):
    rule_id: Literal["PERF-005"]
    severity: Literal["error"]
    trace_count: int = Field(gt=0)
    correlation_id: str
    clock_domain: str
    completed_ns: str = Field(pattern=r"^-?[0-9]{1,20}$")
    elapsed_ns: str = Field(pattern=r"^[0-9]{1,20}$")
    lower_ns: str = Field(pattern=r"^[0-9]{1,20}$")


class PipelineReport(Contract):
    name: str
    budget_ms: float | None
    waterfall: list[WaterfallStage]
    end_to_end: LatencySummary
    traces: list[PipelineTrace]
    ignored_event_count: int
    budget_alert: PipelineBudgetAlert | None = None


def _duration(
    start: PipelineEvent, end: PipelineEvent
) -> tuple[DurationMeasurement | None, TransitionIssue | None]:
    if start.clock_domain != end.clock_domain:
        return None, "mixed_clock_domains"
    elapsed = end.timestamp_ns - start.timestamp_ns
    uncertainty = start.uncertainty_ns + end.uncertainty_ns
    if elapsed < 0:
        issue: TransitionIssue = (
            "uncertain_timestamp_order"
            if elapsed + uncertainty >= 0
            else "out_of_order"
        )
        return None, issue
    return DurationMeasurement(
        clock_domain=start.clock_domain,
        start_timestamp_ns=start.timestamp_ns,
        end_timestamp_ns=end.timestamp_ns,
        elapsed_ms=elapsed / 1_000_000,
        lower_ms=max(0, elapsed - uncertainty) / 1_000_000,
        upper_ms=(elapsed + uncertainty) / 1_000_000,
        uncertainty_ns=str(uncertainty),
    ), None


def _transition(
    start_stage: str, end_stage: str, observations: dict[str, list[PipelineEvent]]
) -> Transition:
    starts, ends = observations.get(start_stage, []), observations.get(end_stage, [])
    measurement = None
    issue: TransitionIssue | None
    if not starts or not ends:
        issue = "missing_stage"
    elif len(starts) != 1 or len(ends) != 1:
        issue = "duplicate_stage"
    else:
        measurement, issue = _duration(starts[0], ends[0])
    return Transition(
        from_stage=start_stage, to_stage=end_stage, measurement=measurement, issue=issue
    )


def _budget_status(
    budget_ns: Decimal | None, duration: DurationMeasurement | None
) -> BudgetStatus:
    if budget_ns is None:
        return "unconfigured"
    if duration is None:
        return "unmeasured"
    elapsed = duration.end_timestamp_ns - duration.start_timestamp_ns
    uncertainty = int(duration.uncertainty_ns)
    if max(0, elapsed - uncertainty) > budget_ns:
        return "over_budget"
    if elapsed + uncertainty <= budget_ns:
        return "within_budget"
    return "uncertain"


def _trace(
    correlation_id: str,
    spec: PipelineSpec,
    observations: dict[str, list[PipelineEvent]],
    stage_pairs: list[tuple[str, str]],
    budget_ns: Decimal | None,
) -> PipelineTrace:
    transitions = [_transition(start, end, observations) for start, end in stage_pairs]
    end_to_end = None
    if all(transition.measurement is not None for transition in transitions):
        end_to_end, _issue = _duration(
            observations[spec.stages[0]][0], observations[spec.stages[-1]][0]
        )
    return PipelineTrace(
        correlation_id=correlation_id,
        transitions=transitions,
        missing_stages=[stage for stage in spec.stages if not observations.get(stage)],
        duplicate_stages=[
            stage for stage in spec.stages if len(observations.get(stage, [])) > 1
        ],
        end_to_end=end_to_end,
        completion_timestamp_ns=end_to_end.end_timestamp_ns if end_to_end else None,
        budget_status=_budget_status(budget_ns, end_to_end),
    )


def _percentiles(values: list[float]) -> Latency:
    if len(values) == 1:
        return Latency(p50=values[0], p95=values[0], p99=values[0])
    cuts = quantiles(values, n=100, method="inclusive")
    return Latency(p50=cuts[49], p95=cuts[94], p99=cuts[98])


def _summary(measurements: Iterable[DurationMeasurement | None]) -> LatencySummary:
    measured = [measurement for measurement in measurements if measurement is not None]
    if not measured:
        return LatencySummary(sample_count=0)
    return LatencySummary(
        sample_count=len(measured),
        latency_ms=_percentiles([measurement.elapsed_ms for measurement in measured]),
        lower_ms=_percentiles([measurement.lower_ms for measurement in measured]),
        upper_ms=_percentiles([measurement.upper_ms for measurement in measured]),
    )


def _budget_alert(traces: list[PipelineTrace]) -> PipelineBudgetAlert | None:
    strongest: tuple[int, int, PipelineTrace, DurationMeasurement] | None = None
    count = 0
    for trace in traces:
        measurement = trace.end_to_end
        if trace.budget_status != "over_budget" or measurement is None:
            continue
        elapsed = measurement.end_timestamp_ns - measurement.start_timestamp_ns
        lower = max(0, elapsed - int(measurement.uncertainty_ns))
        if strongest is None or lower > strongest[0]:
            strongest = lower, elapsed, trace, measurement
        count += 1
    if strongest is None:
        return None
    lower, elapsed, trace, measurement = strongest
    return PipelineBudgetAlert(
        rule_id="PERF-005",
        severity="error",
        trace_count=count,
        correlation_id=trace.correlation_id,
        clock_domain=measurement.clock_domain,
        completed_ns=str(measurement.end_timestamp_ns),
        elapsed_ns=str(elapsed),
        lower_ns=str(lower),
    )


def analyze_pipeline(
    spec: PipelineSpec, events: Iterable[PipelineEvent]
) -> PipelineReport:
    stages = set(spec.stages)
    stage_pairs = list(zip(spec.stages[:-1], spec.stages[1:], strict=True))
    observations: dict[str, dict[str, list[PipelineEvent]]] = defaultdict(
        lambda: defaultdict(list)
    )
    ignored_events = 0
    budget_ns = (
        Decimal(str(spec.budget_ms)) * 1_000_000 if spec.budget_ms is not None else None
    )
    for event in events:
        if event.stage in stages:
            observations[event.correlation_id][event.stage].append(event)
        else:
            ignored_events += 1

    traces = [
        _trace(correlation_id, spec, observed, stage_pairs, budget_ns)
        for correlation_id, observed in sorted(observations.items())
    ]
    return PipelineReport(
        name=spec.name,
        budget_ms=spec.budget_ms,
        waterfall=[
            WaterfallStage(
                from_stage=start,
                to_stage=end,
                timing=_summary(
                    trace.transitions[index].measurement for trace in traces
                ),
            )
            for index, (start, end) in enumerate(stage_pairs)
        ],
        end_to_end=_summary(trace.end_to_end for trace in traces),
        traces=traces,
        ignored_event_count=ignored_events,
        budget_alert=_budget_alert(traces),
    )
