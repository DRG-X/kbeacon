import shutil
from pathlib import Path

from lens_core.models import (
    ClockState,
    Endpoint,
    Node,
    QoS,
    Snapshot,
    Topic,
    TopicStats,
)
from lens_workspace import compare_runtime, extract_code_graph, scan_workspace

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"
SOURCE = FIXTURES / "ws_timer_rate"
NODE = "/lab/timer_rate_probe"
TOPIC = "/lab/timer_rate"
TYPE = "std_msgs/msg/String"


def sampled_rate(hz: float) -> Snapshot:
    snapshot = Snapshot.model_validate_json(
        (FIXTURES / "snapshots/jazzy-fastrtps-healthy.json").read_bytes()
    )
    snapshot.clock = ClockState(system_time_nodes=[NODE])
    snapshot.nodes = [
        Node(
            fqn=NODE,
            name="timer_rate_probe",
            namespace="/lab",
            endpoints=[
                Endpoint(
                    node_fqn=NODE,
                    kind="pub",
                    topic=TOPIC,
                    type=TYPE,
                    gid="001",
                    qos=QoS(),
                )
            ],
        )
    ]
    snapshot.topics = [
        Topic(
            name=TOPIC,
            types=[TYPE],
            stats=TopicStats(
                topic=TOPIC,
                window_s=10,
                hz_avg=hz,
                hz_min=hz,
                hz_max=hz,
                jitter_cv=0,
                bw_bytes_s=100,
                msg_count=round(hz * 10),
                last_msg_age_ms=12,
                monitor_mode="rate_only",
            ),
        )
    ]
    return snapshot


def test_timer_rate_uses_exact_source_and_unique_wall_clock_publisher() -> None:
    graph = extract_code_graph(scan_workspace(SOURCE))
    fault = sampled_rate(8.0)
    [finding] = compare_runtime(graph, fault).rate_findings
    assert finding.rule_id == "PERF-003" and finding.entities == [NODE, TOPIC]
    assert finding.evidence[0].payload == {
        "period_s": 0.05,
        "expected_hz": 20.0,
        "measured_hz": 8.0,
        "rate_fraction_limit": 0.8,
        "window_s": 10,
        "message_count": 80,
    }
    [anchor] = finding.code_refs
    assert (anchor.file, anchor.line, anchor.col) == (
        "timer_rate_probe/speaker.py",
        20,
        23,
    )
    assert compare_runtime(graph, sampled_rate(16)).rate_findings == ()

    fault.clock = ClockState(sim_time_nodes=[NODE])
    assert compare_runtime(graph, fault).rate_findings == ()
    fault.clock = ClockState(system_time_nodes=[NODE])
    fault.nodes[0].endpoints.append(
        fault.nodes[0].endpoints[0].model_copy(update={"gid": "002"})
    )
    assert compare_runtime(graph, fault).rate_findings == ()


def test_conditional_publication_has_no_guaranteed_timer_cadence(
    tmp_path: Path,
) -> None:
    workspace = shutil.copytree(SOURCE, tmp_path / "workspace")
    path = workspace / "timer_rate_probe/speaker.py"
    path.write_text(
        path.read_text().replace(
            '        self._publisher.publish(String(data="sample"))',
            '        if self._delay > 0:\n            self._publisher.publish(String(data="sample"))',
        ),
        encoding="utf-8",
    )
    graph = extract_code_graph(scan_workspace(workspace))
    assert compare_runtime(graph, sampled_rate(8.0)).rate_findings == ()
