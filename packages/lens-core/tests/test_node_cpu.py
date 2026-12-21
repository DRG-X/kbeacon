import importlib
import os
from datetime import datetime, timezone
from pathlib import Path

import pytest
from lens_core.models import Node, ProcessCpuSample, Snapshot
from lens_core.rules import evaluate_snapshot
from lens_core.rules.context import RuleConfig


def node(*percentages: float) -> Node:
    return Node(
        fqn="/worker",
        name="worker",
        namespace="/",
        pid=123,
        pid_confidence=0.9,
        cpu_percent=percentages[-1] if percentages else 99,
        cpu_samples=tuple(
            ProcessCpuSample(interval_s=5, cpu_percent=value) for value in percentages
        ),
    )


def snapshot(*nodes: Node) -> Snapshot:
    return Snapshot(
        source_id="cpu-fixture",
        ts=datetime(2026, 1, 1, tzinfo=timezone.utc),
        ros_distro="jazzy",
        rmw="rmw_cyclonedds_cpp",
        domain_id=0,
        nodes=list(nodes),
    )


def findings(*nodes: Node, settings: RuleConfig | None = None):
    return [
        item
        for item in evaluate_snapshot(snapshot(*nodes), settings=settings)
        if item.rule_id == "PERF-006"
    ]


def test_warns_at_thirty_measured_seconds_and_uses_configured_thresholds():
    [finding] = findings(node(99, 99, 99, 99, 99, 99))
    assert finding.entities == ["/worker"]
    assert finding.severity == "warning"
    assert finding.evidence[0].payload == {
        "pid": 123,
        "cpu_percent": 99,
        "threshold_percent": 90,
        "observed_seconds": 30,
        "intervals": 6,
    }
    assert findings(node(94, 94, 94), settings=RuleConfig(node_cpu_min_seconds=15))
    assert not findings(
        node(94, 94, 94),
        settings=RuleConfig(node_cpu_min_seconds=15, node_cpu_percent=94),
    )


@pytest.mark.parametrize(
    "values", [(), (99,) * 5, (99, 99, 90, 99, 99, 99), (90,) * 6, (99,) * 6 + (25,)]
)
def test_abstains_for_short_or_interrupted_measurements(values):
    assert not findings(node(*values))


def test_requires_an_unambiguous_high_confidence_pid_mapping():
    high = node(*(99,) * 6)
    assert not findings(high, high)
    assert not findings(high.model_copy(update={"pid": None}))
    assert not findings(high.model_copy(update={"pid_confidence": 0.55}))
    assert not findings(high.model_copy(update={"cpu_samples": None}))


def test_process_reader_resets_on_graph_ambiguity_sampling_gap_and_pid_reuse(
    tmp_path, monkeypatch
):
    agent = Path(__file__).resolve().parents[2] / "lens-agent"
    monkeypatch.syspath_prepend(str(agent))
    processes = importlib.import_module("lens_agent.processes")
    root = tmp_path / "proc"
    (root / "self").mkdir(parents=True)
    (root / "self/stat").touch()
    monkeypatch.setattr(
        processes,
        "Path",
        lambda path: (
            root / path[6:]
            if path.startswith("/proc/")
            else root
            if path == "/proc"
            else Path(path)
        ),
    )

    pid = os.getpid() + 1_000_000
    directory = root / str(pid)
    directory.mkdir()
    (directory / "cmdline").write_bytes(b"node\0--ros-args\0-r\0__node:=worker\0")
    reader = processes.ProcessReader()

    def capture(now: int, *, start: int = 1, count: int = 1) -> Snapshot:
        fields = ["0"] * 22
        fields[11] = str(now * os.sysconf("SC_CLK_TCK"))
        fields[19] = str(start)
        fields[21] = "1"
        (directory / "stat").write_text(f"{pid} (worker) {' '.join(fields)}")
        current = snapshot(
            *(Node(fqn="/worker", name="worker", namespace="/") for _ in range(count))
        )
        reader.update(current, now)
        return current

    for now in range(0, 30, 5):
        assert not findings(*capture(now).nodes)
    baseline = capture(30)
    assert findings(*baseline.nodes)
    assert not findings(*capture(31, count=2).nodes)
    assert capture(35).nodes[0].cpu_samples is None
    assert capture(40).nodes[0].cpu_samples
    assert capture(50).nodes[0].cpu_samples is None
    assert capture(55).nodes[0].cpu_samples
    reused = capture(60, start=2).nodes[0]
    assert (
        reused.pid == pid and reused.cpu_percent is None and reused.cpu_samples is None
    )
    assert len(baseline.nodes[0].cpu_samples or ()) == 6
