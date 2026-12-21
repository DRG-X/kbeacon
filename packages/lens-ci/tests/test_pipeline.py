import json
from collections.abc import Sequence

from lens_ci.cli import main
from lens_ci.pipeline import PipelineEvent, PipelineSpec, analyze_pipeline
from lens_core.models import Latency


def event(
    stage: str,
    time_ms: int,
    *,
    correlation_id: str = "frame",
    clock: str = "steady",
    uncertainty_ms: int = 0,
) -> PipelineEvent:
    return PipelineEvent(
        correlation_id=correlation_id,
        stage=stage,
        timestamp_ns=time_ms * 1_000_000,
        clock_domain=clock,
        uncertainty_ns=uncertainty_ms * 1_000_000,
    )


def test_waterfall_matches_known_ground_truth() -> None:
    pipeline = PipelineSpec(
        name="navigation", stages=["camera", "detect", "plan"], budget_ms=300
    )
    events = []
    for index in range(101):
        start = 1000 * index
        correlation = f"frame-{index:03}"
        events.extend(
            [
                event("camera", start, correlation_id=correlation),
                event("detect", start + 20 + index, correlation_id=correlation),
                event("plan", start + 30 + 3 * index, correlation_id=correlation),
            ]
        )

    report = analyze_pipeline(pipeline, reversed(events))
    assert report.end_to_end.sample_count == 101
    assert report.end_to_end.latency_ms == Latency(p50=180, p95=315, p99=327)
    assert [stage.timing.latency_ms for stage in report.waterfall] == [
        Latency(p50=70, p95=115, p99=119),
        Latency(p50=110, p95=200, p99=208),
    ]
    violations = [
        trace for trace in report.traces if trace.budget_status == "over_budget"
    ]
    assert len(violations) == 10
    assert violations[0].correlation_id == "frame-091"
    assert violations[0].completion_timestamp_ns == 91_303_000_000
    alert = report.budget_alert
    assert alert is not None and alert.rule_id == "PERF-005"
    assert alert.trace_count == 10 and alert.correlation_id == "frame-100"
    assert alert.lower_ns == "330000000" and alert.completed_ns == "100330000000"


def test_incomplete_paths_and_instrumentation_uncertainty() -> None:
    pipeline = PipelineSpec(
        name="navigation", stages=["camera", "detect", "plan"], budget_ms=10
    )
    captures: Sequence[PipelineEvent] = [
        event("camera", 100, uncertainty_ms=1),
        event("detect", 108, uncertainty_ms=2),
        event("plan", 110, uncertainty_ms=1),
        event("camera", 200, correlation_id="missing"),
        event("detect", 205, correlation_id="missing"),
    ]
    report = analyze_pipeline(pipeline, captures)

    assert report.end_to_end.lower_ms == Latency(p50=8, p95=8, p99=8)
    assert report.end_to_end.upper_ms == Latency(p50=12, p95=12, p99=12)
    assert report.end_to_end.sample_count == 1
    assert report.budget_alert is None
    assert report.traces[0].budget_status == "uncertain"
    assert report.traces[1].missing_stages == ["plan"]
    assert report.traces[1].budget_status == "unmeasured"
    assert report.waterfall[0].timing.sample_count == 2
    assert report.waterfall[1].timing.sample_count == 1


def test_invalid_matches_are_explained_and_excluded() -> None:
    report = analyze_pipeline(
        PipelineSpec(name="two-events", stages=["a", "b"]),
        [
            event("a", 0, correlation_id="clock", clock="robot-a"),
            event("b", 1, correlation_id="clock", clock="robot-b"),
            event("a", 10, correlation_id="duplicate"),
            event("a", 11, correlation_id="duplicate"),
            event("b", 20, correlation_id="duplicate"),
            event("a", 10, correlation_id="reversed"),
            event("b", 5, correlation_id="reversed"),
            event("a", 10, correlation_id="uncertain", uncertainty_ms=5),
            event("b", 9, correlation_id="uncertain"),
            event("other", 0, correlation_id="unrelated"),
        ],
    )

    assert report.ignored_event_count == 1
    assert report.end_to_end.sample_count == 0
    assert report.end_to_end.latency_ms is None
    assert [trace.transitions[0].issue for trace in report.traces] == [
        "mixed_clock_domains",
        "duplicate_stage",
        "out_of_order",
        "uncertain_timestamp_order",
    ]
    assert report.traces[1].duplicate_stages == ["a"]


def test_cli_gate_preserves_a_one_nanosecond_budget_overrun_and_uncertainty(
    tmp_path, capsys
):
    start = 1_700_000_000_000_000_001
    budget_ns = 10**18
    spec = {"name": "precise", "stages": ["input", "output"], "budget_ms": 10**12}
    events = [
        {
            "correlation_id": tag,
            "stage": stage,
            "timestamp_ns": timestamp,
            "clock_domain": "steady",
            "uncertainty_ns": uncertainty,
        }
        for tag, end, error in (
            ("over", start + budget_ns + 1, 0),
            ("uncertain", start + budget_ns + 1, 1),
        )
        for stage, timestamp, uncertainty in (
            ("input", start, 0),
            ("output", end, error),
        )
    ]
    path = tmp_path / "pipeline.json"
    path.write_text(json.dumps({"spec": spec, "events": events}))
    assert main(["pipeline", str(path)]) == 0
    capsys.readouterr()
    assert main(["pipeline", str(path), "--fail-on-budget"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert [trace["budget_status"] for trace in report["traces"]] == [
        "over_budget",
        "uncertain",
    ]
    assert report["budget_alert"]["trace_count"] == 1
    assert report["budget_alert"]["lower_ns"] == str(budget_ns + 1)
    assert report["budget_alert"]["completed_ns"] == str(start + budget_ns + 1)
    path.write_text(json.dumps({"spec": spec, "events": events[2:]}))
    assert main(["pipeline", str(path), "--fail-on-budget"]) == 0
    assert json.loads(capsys.readouterr().out)["budget_alert"] is None
