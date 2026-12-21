import csv
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from xml.etree import ElementTree

from lens_ci import (
    NodeMetrics,
    RunReport,
    ScenarioRun,
    Thresholds,
    TopicMetrics,
    compare_reports,
    report_from_snapshots,
)
from lens_ci import cli as ci_cli
from lens_ci.cli import main
from lens_ci.digest import DigestFact, DigestSelection
from lens_ci.scenario import _create_args
from lens_core.models import (
    Endpoint,
    HostState,
    Latency,
    Node,
    QoS,
    Snapshot,
    Topic,
    TopicStats,
)


def run(run_id: str, hz: float, latency: float, **kwargs: object) -> ScenarioRun:
    return ScenarioRun.model_validate(
        {
            "run_id": run_id,
            "topics": {"/scan": {"hz": hz, "jitter_cv": 0.01}},
            "pipelines": {
                "perception": {"p50": latency, "p95": latency, "p99": latency}
            },
            **kwargs,
        }
    )


def finding(
    fingerprint: str, severity: str = "error", status: str = "open"
) -> dict[str, object]:
    return {
        "id": fingerprint,
        "rule_id": "QOS-001",
        "category": "qos",
        "severity": severity,
        "title": "Incompatible quality of service",
        "summary": "Observed endpoints do not agree.",
        "entities": ["/camera", "/scan"],
        "evidence": [],
        "confidence": 1.0,
        "first_seen": "2026-11-28T00:00:00Z",
        "last_seen": "2026-11-28T00:00:00Z",
        "source_id": "fixture",
        "status": status,
    }


def test_default_thresholds_and_a_missing_measurement() -> None:
    baseline = RunReport(runs=[run("base", 100, 10)])
    exactly_at_limit = RunReport(runs=[run("current", 85, 12)])
    assert compare_reports(baseline, exactly_at_limit).passed

    regressed = RunReport(runs=[run("current", 84, 12.1)])
    result = compare_reports(baseline, regressed)
    assert not result.passed
    assert {check.metric for check in result.metrics if check.failed} == {
        "topic_hz",
        "pipeline_p95_ms",
    }

    missing = compare_reports(baseline, RunReport(runs=[ScenarioRun(run_id="current")]))
    assert not missing.passed
    assert all(check.current is None for check in missing.metrics)
    assert all(check.reason == "missing_measurement" for check in missing.metrics)


def test_findings_match_across_runs_and_escalation_counts() -> None:
    baseline = RunReport(
        runs=[run("base", 100, 10, findings=[finding("old", "warning")])]
    )
    current = RunReport(runs=[run("current", 100, 10, findings=[finding("new")])])
    result = compare_reports(baseline, current)
    assert [item.id for item in result.blocking_findings] == ["new"]
    assert [item.id for item in result.escalated_findings] == ["new"]
    assert not result.new_findings and not result.resolved_findings
    assert not result.passed
    assert compare_reports(baseline, current, Thresholds(new_error_findings=1)).passed

    muted = RunReport(
        runs=[run("current", 100, 10, findings=[finding("new", status="muted")])]
    )
    result = compare_reports(baseline, muted)
    assert result.passed
    assert [item.id for item in result.resolved_findings] == ["old"]


def test_three_runs_explain_node_presence_rate_and_finding_variance() -> None:
    normal = NodeMetrics(topic_hz={"/scan": 10})
    slow = NodeMetrics(topic_hz={"/scan": 3})
    report = RunReport(
        runs=[
            run("one", 10, 1, nodes={"/camera": normal, "/flaky": normal}),
            run("two", 3, 1, nodes={"/camera": slow}, findings=[finding("qos")]),
            run("three", 10, 1, nodes={"/camera": normal, "/flaky": normal}),
        ]
    )
    found = {node.node: node for node in compare_reports(report, report).flaky_nodes}
    assert found["/flaky"].present_runs == ["one", "three"]
    assert found["/flaky"].missing_runs == ["two"]
    assert found["/camera"].rates[0].hz_by_run == {"one": 10, "two": 3, "three": 10}
    assert found["/camera"].findings_by_run == {
        "one": [],
        "two": ["QOS-001 /camera, /scan"],
        "three": [],
    }


def test_capture_uses_canonical_snapshots_and_avoids_shared_topic_attribution() -> None:
    def publisher(name: str) -> Node:
        return Node(
            fqn=name,
            name=name[1:],
            namespace="/",
            endpoints=[
                Endpoint(
                    node_fqn=name,
                    topic="/scan",
                    type="example",
                    kind="pub",
                    gid=name,
                    qos=QoS(),
                )
            ],
        )

    def snapshot(hz: float, nodes: list[Node]) -> Snapshot:
        return Snapshot(
            source_id="fixture",
            ts=datetime(2026, 11, 28, tzinfo=timezone.utc),
            ros_distro="jazzy",
            rmw="example",
            domain_id=1,
            nodes=nodes,
            topics=[
                Topic(
                    name="/scan",
                    types=["example"],
                    stats=TopicStats(
                        topic="/scan",
                        window_s=10,
                        hz_avg=hz,
                        hz_min=hz,
                        hz_max=hz,
                        jitter_cv=0.01,
                        bw_bytes_s=100,
                        msg_count=10,
                        last_msg_age_ms=1,
                        monitor_mode="rate_only",
                    ),
                )
            ],
            host=HostState(cpu_percent=2, memory_bytes=12),
        )

    captured = report_from_snapshots(
        "one",
        [
            snapshot(10, [publisher("/camera")]),
            snapshot(30, [publisher("/camera"), publisher("/alt")]),
        ],
        pipelines={"perception": Latency(p50=1, p95=2, p99=3)},
        health_score=98,
    )
    assert captured.topics["/scan"] == TopicMetrics(hz=20, jitter_cv=0.01)
    assert captured.nodes["/camera"].topic_hz == {"/scan": 10}
    assert captured.nodes["/alt"].topic_hz == {}
    assert captured.host == HostState(cpu_percent=2, memory_bytes=12)
    assert captured.pipelines["perception"].p95 == 2
    assert captured.health_score == 98


def test_cli_returns_failure_and_writes_machine_and_human_reports(
    tmp_path: Path,
) -> None:
    baseline_input = tmp_path / "base-report.json"
    baseline_input.write_text(RunReport(runs=[run("base", 100, 10)]).model_dump_json())
    baseline = tmp_path / "baseline.json"
    assert main(["baseline", str(baseline_input), "--output", str(baseline)]) == 0
    assert RunReport.model_validate_json(baseline.read_text()).runs[0].run_id == "base"

    current = tmp_path / "report.json"
    current.write_text(RunReport(runs=[run("current", 84, 10)]).model_dump_json())
    sarif, junit, markdown = (
        tmp_path / name for name in ("diff.sarif", "diff.xml", "diff.md")
    )
    assert (
        main(
            [
                "compare",
                str(baseline),
                str(current),
                "--sarif",
                str(sarif),
                "--junit",
                str(junit),
                "--markdown",
                str(markdown),
            ]
        )
        == 1
    )
    assert (
        json.loads(sarif.read_text())["runs"][0]["results"][0]["ruleId"]
        == "CI-topic_hz"
    )
    assert ElementTree.parse(junit).getroot().attrib["failures"] == "1"
    assert "16.0%" in markdown.read_text()


def test_zero_latency_baseline_and_disabled_optional_metric() -> None:
    baseline = RunReport(runs=[run("base", 100, 0, host={"cpu_percent": 10})])
    current = RunReport(runs=[run("current", 100, 1, host={"cpu_percent": 200})])
    result = compare_reports(baseline, current)
    (failing_metric,) = [check for check in result.metrics if check.failed]
    assert failing_metric.metric == "pipeline_p95_ms"
    assert failing_metric.regression_pct is None
    result = compare_reports(baseline, current, Thresholds(cpu_growth_pct=20))
    assert {check.metric for check in result.metrics if check.failed} == {
        "pipeline_p95_ms",
        "cpu_percent",
    }


def test_ai_digest_ranks_only_bounded_facts_and_preserves_gate(
    tmp_path, capsys
) -> None:
    baseline = tmp_path / "baseline.json"
    current = tmp_path / "current.json"
    report = tmp_path / "comment.md"
    baseline.write_text(RunReport(runs=[run("baseline", 100, 10)]).model_dump_json())
    private = finding("fixture-error")
    private["entities"] = ["/private_topic"]
    private["summary"] = "Local detail for @example on /private_topic."
    current.write_text(
        RunReport(runs=[run("current", 70, 10, findings=[private])]).model_dump_json()
    )

    class Provider:
        maximum_cost_microusd = 4
        refs = (0,)
        calls = 0

        def rank(self, facts: tuple[DigestFact, ...]) -> DigestSelection:
            self.calls += 1
            assert "/private_topic" not in repr(facts)
            assert "@example" not in repr(facts)
            assert facts[0] == DigestFact(0, "finding", "error")
            return DigestSelection(refs=self.refs, cost_microusd=2)

    provider = Provider()
    command = ["compare", str(baseline), str(current), "--markdown", str(report)]
    assert main(command, digest_provider=provider, digest_budget_microusd=4) == 1
    assert provider.calls == 0
    assert "AI-selected evidence" not in report.read_text()
    assert (
        main([*command, "--ai"], digest_provider=provider, digest_budget_microusd=3)
        == 1
    )
    assert provider.calls == 0
    assert "AI-selected evidence" not in report.read_text()

    assert (
        main([*command, "--ai"], digest_provider=provider, digest_budget_microusd=4)
        == 1
    )
    assert provider.calls == 1
    markdown = report.read_text()
    assert "AI-selected evidence" in markdown
    assert "Local detail for &#64;example on /private&#95;topic." in markdown

    provider.refs = (99,)
    assert (
        main([*command, "--ai"], digest_provider=provider, digest_budget_microusd=4)
        == 1
    )
    assert provider.calls == 2
    assert "AI-selected evidence" not in report.read_text()
    assert "AI summary unavailable" in capsys.readouterr().err


def test_cli_reads_repeated_capture_files(tmp_path: Path) -> None:
    captures = []
    for index in range(1, 4):
        path = tmp_path / f"capture-{index}.json"
        path.write_text(
            json.dumps(
                {
                    "run_id": str(index),
                    "snapshots": [
                        {
                            "source_id": "fixture",
                            "ts": "2026-11-28T00:00:00Z",
                            "ros_distro": "jazzy",
                            "rmw": "example",
                            "domain_id": 0,
                            "nodes": []
                            if index == 2
                            else [{"fqn": "/flaky", "name": "flaky", "namespace": "/"}],
                        }
                    ],
                }
            )
        )
        captures.extend(["--capture", str(path)])

    report_path = tmp_path / "report.json"
    assert main(["run", *captures, "--output", str(report_path)]) == 0
    report = RunReport.model_validate_json(report_path.read_bytes())
    assert compare_reports(report, report).flaky_nodes[0].missing_runs == ["2"]


def test_rule_file_gates_captured_scenarios(tmp_path: Path) -> None:
    fixture = (
        Path(__file__).resolve().parents[3] / "fixtures/custom_rules/scan-rate.yaml"
    )
    rule = tmp_path / "scan.yaml"
    rule.write_text(fixture.read_text().replace("severity: warning", "severity: error"))
    settings = tmp_path / "thresholds.json"
    settings.write_text('{"hz_drop_pct": 100}')
    reports = []
    for run_id, rate in (("baseline", 20), ("fault", 8)):
        capture = tmp_path / f"{run_id}-capture.json"
        report = tmp_path / f"{run_id}-report.json"
        snapshot = Snapshot(
            source_id="fixture",
            ts=datetime(2026, 11, 28, tzinfo=timezone.utc),
            ros_distro="jazzy",
            rmw="example",
            domain_id=0,
            topics=[
                Topic(
                    name="/scan",
                    types=["sensor_msgs/msg/LaserScan"],
                    stats=TopicStats(
                        topic="/scan",
                        window_s=1,
                        hz_avg=rate,
                        hz_min=rate,
                        hz_max=rate,
                        jitter_cv=0,
                        bw_bytes_s=1200,
                        msg_count=rate,
                        last_msg_age_ms=4,
                        monitor_mode="rate_only",
                    ),
                )
            ],
        )
        capture.write_text(
            json.dumps(
                {"run_id": run_id, "snapshots": [snapshot.model_dump(mode="json")]}
            )
        )
        assert (
            main(
                [
                    "run",
                    "--capture",
                    str(capture),
                    "--rule-file",
                    str(rule),
                    "--output",
                    str(report),
                ]
            )
            == 0
        )
        reports.append(report)
    baseline, fault = [
        RunReport.model_validate_json(path.read_bytes()) for path in reports
    ]
    assert not baseline.runs[0].findings
    [diagnostic] = fault.runs[0].findings
    assert diagnostic.rule_id == "CUSTOM-SCAN-RATE"
    assert diagnostic.evidence[0].payload["measured"] == 8
    assert main(["compare", *map(str, reports), "--thresholds", str(settings)]) == 1


def test_cli_uses_static_launch_nodes_as_scenario_readiness(
    tmp_path, monkeypatch
) -> None:
    workspace = Path(__file__).resolve().parents[3] / "fixtures/ws_launch_graph"
    launch = "launch_graph_probe/launch/talker.launch.py"
    readiness = []

    def scenario(*args, expected_nodes, **options):
        readiness.append(expected_nodes)
        return RunReport(runs=[run("sample", 20, 0)])

    monkeypatch.setattr(ci_cli, "run_container_scenarios", scenario)
    command = [
        "run",
        "--image",
        "fixture",
        "--workspace",
        str(workspace),
        "--expected-node",
        "/additional",
        "--output",
        str(tmp_path / "report.json"),
    ]
    assert main([*command, "--launch-file", launch, "--", "driver"]) == 0
    assert readiness == [["/additional", "/lab/stream"]]
    assert main([*command, "--launch-file", str(__file__), "--", "driver"]) == 4
    dynamic = shutil.copytree(workspace, tmp_path / "dynamic")
    dynamic_launch = dynamic / launch
    dynamic_launch.write_text(
        dynamic_launch.read_text().replace('name="stream"', "name=get_name()")
    )
    command[command.index(str(workspace))] = str(dynamic)
    assert main([*command, "--launch-file", launch, "--", "driver"]) == 4
    assert readiness == [["/additional", "/lab/stream"]]


def test_docker_command_preserves_argv_and_uses_private_container_options(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "work, with space"
    driver = ["python3", "driver.py", "one argument ; echo sample"]
    command = _create_args("test-container", "example:local", workspace, driver)
    assert command[-5:] == ["--", "example:local", *driver]
    assert {"--pull=never", "--network=none", "--read-only", "--cap-drop=ALL"}.issubset(
        command
    )
    assert next(csv.reader([command[command.index("--mount") + 1]])) == [
        "type=bind",
        f"source={workspace}",
        "target=/workspace",
        "readonly",
    ]


def test_scenario_file_reuses_the_docker_runner(tmp_path: Path, monkeypatch) -> None:
    workspace = Path(__file__).resolve().parents[3] / "fixtures/ws_launch_graph"
    command = ["python3", "driver.py", "one argument ; echo sample", ""]
    settings = {
        "image": "example:local",
        "workspace": str(workspace),
        "argv": command,
        "duration": 12.5,
        "readiness_timeout": 8,
        "repetitions": 2,
        "expected_nodes": ["/additional", "/lab/stream"],
        "launch_file": "launch_graph_probe/launch/talker.launch.py",
        "container_user": "42:43",
    }
    configuration = tmp_path / "scenario with spaces.json"
    configuration.write_text(json.dumps(settings))
    observed = []

    def run_docker(image, mount, argv, **options):
        observed.append((image, mount, argv, options))
        return RunReport(runs=[run("sample", 20, 0)])

    monkeypatch.setattr(ci_cli, "run_container_scenarios", run_docker)
    report = tmp_path / "report.json"
    arguments = ["run", "--scenario", str(configuration), "--output", str(report)]
    assert main(arguments) == 0
    assert RunReport.model_validate_json(report.read_bytes()).runs[0].run_id == "sample"
    assert observed == [
        (
            "example:local",
            workspace,
            command,
            {
                "expected_nodes": ["/additional", "/lab/stream"],
                "duration": 12.5,
                "readiness_timeout": 8,
                "repetitions": 2,
                "container_user": "42:43",
                "extra_rules": (),
            },
        )
    ]

    for invalid in (
        ["--capture", "existing.json"],
        ["--image", "different:local"],
        ["--workspace", "."],
        ["--expected-node", "/ignored"],
        ["--", "another-driver"],
    ):
        assert main([*arguments, *invalid]) == 4
    for invalid_settings in (
        dict(settings, argv="python3 driver.py"),
        dict(settings, duration=0),
        dict(settings, repeat=99),
        dict(settings, launch_file=str(__file__)),
    ):
        configuration.write_text(json.dumps(invalid_settings))
        assert main(arguments) == 4
    assert len(observed) == 1
