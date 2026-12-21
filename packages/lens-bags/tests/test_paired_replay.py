"""Companion evidence must come from fresh, ordered observations."""

import json
import runpy
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from lens_bags import BagError, index_bag, replay_bag
from lens_cli.main import main
from lens_core.models import Snapshot, TfFrame, TfSnapshot

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"
START = 1_700_000_000_000_000_000
SECOND = 1_000_000_000


@pytest.fixture(scope="module")
def bags(tmp_path_factory):
    output = tmp_path_factory.mktemp("paired-replay")
    runpy.run_path(str(FIXTURES / "bags/generate.py"))["generate"](output)
    return output


def _graph(case: str, offset_ms: int) -> Snapshot:
    snapshot = Snapshot.model_validate_json(
        (FIXTURES / f"snapshots/jazzy-fastrtps-{case}.json").read_bytes()
    )
    return snapshot.model_copy(
        update={
            "source_id": "paired-fixture",
            "ts": datetime.fromtimestamp(START // SECOND, timezone.utc)
            + timedelta(milliseconds=offset_ms),
            "domain_id": 4,
        }
    )


def _write(path: Path, *snapshots: Snapshot) -> Path:
    path.write_text("\n".join(item.model_dump_json() for item in snapshots) + "\n")
    return path


@pytest.mark.parametrize("name", ["sample.mcap", "sqlite"])
def test_replay_pairs_only_fresh_nonfuture_graph_observations(bags, tmp_path, name):
    fault = _graph("qos_001", 2_000)
    fault.tf = TfSnapshot(
        frames=[
            TfFrame(id="cycle_a", parent="cycle_b", is_static=True),
            TfFrame(id="cycle_b", parent="cycle_a", is_static=True),
        ]
    )
    companion = _write(
        tmp_path / "graph.jsonl",
        _graph("healthy", 1_200),
        fault,
        _graph("healthy", 3_800),
    )
    bag = index_bag(bags / name, tmp_path / "cache")
    before, fault_frame, stale_frame, healthy_frame = replay_bag(
        bag,
        start_ns=START,
        end_ns=START + 4 * SECOND,
        topics=["/reading"],
        graph_capture=companion,
        graph_max_age_ns=400_000_000,
    )
    assert before.timestamp_ns == START + SECOND
    for unpaired in (before, stale_frame):
        assert unpaired.snapshot.rmw == "unknown"
        assert unpaired.snapshot.nodes == []
        assert unpaired.snapshot.env["domain_id_known"] is False
        assert "endpoint_graph" in unpaired.missing_evidence

    assert fault_frame.snapshot.rmw == fault.rmw
    assert fault_frame.snapshot.domain_id == 4
    assert fault_frame.snapshot.env["domain_id_known"] is True
    assert "endpoint_graph" not in fault_frame.missing_evidence
    assert [topic.name for topic in fault_frame.snapshot.topics] == ["/reading"]
    graph_findings = [
        item for item in fault_frame.findings if item.rule_id in {"QOS-001", "TF-007"}
    ]
    assert {item.rule_id for item in graph_findings} == {"QOS-001", "TF-007"}
    for finding in graph_findings:
        assert finding.last_seen == fault.ts
        assert finding.source_id == bag.bag_id
        assert all(item.kind != "bag_range" for item in finding.evidence)
        assert finding.evidence[-1].payload == {
            "source_id": fault.source_id,
            "timestamp_ns": str(START + 2 * SECOND),
            "age_ns": 0,
            "ros_distro": fault.ros_distro,
            "rmw": fault.rmw,
            "domain_id": 4,
        }
    assert healthy_frame.snapshot.tf.frames == []
    assert not {item.rule_id for item in healthy_frame.findings} & {"QOS-001", "TF-007"}


def test_invalid_companion_after_selected_range_fails_validation(bags, tmp_path):
    bag = index_bag(bags / "sample.mcap", tmp_path / "cache")
    capture = _write(
        tmp_path / "reversed.jsonl",
        _graph("healthy", 4_000),
        _graph("healthy", 3_000),
    )
    with pytest.raises(BagError, match="increase in UTC order"):
        list(replay_bag(bag, end_ns=START + SECOND, graph_capture=capture))

    shifted = _graph("healthy", 5_000).model_copy(update={"source_id": "different"})
    _write(capture, _graph("healthy", 4_000), shifted)
    with pytest.raises(BagError, match="one observed source"):
        list(replay_bag(bag, end_ns=START + SECOND, graph_capture=capture))


def test_replay_cli_reads_companion_capture(bags, tmp_path, capsys):
    bag_path = bags / "sample.mcap"
    companion = _write(tmp_path / "graph.jsonl", _graph("qos_001", 1_000))
    assert (
        main(
            [
                "bag",
                "replay",
                str(bag_path),
                "--cache",
                str(tmp_path / "cache"),
                "--end-ns",
                str(START + SECOND),
                "--graph-capture",
                str(companion),
            ]
        )
        == 0
    )
    frame = json.loads(capsys.readouterr().out)
    assert "QOS-001" in {finding["rule_id"] for finding in frame["findings"]}
