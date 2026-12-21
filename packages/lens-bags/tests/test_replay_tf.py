from __future__ import annotations

import runpy
from datetime import datetime, timezone
from pathlib import Path

import pytest
from lens_bags import index_bag, replay_bag
from lens_core.models import Snapshot
from mcap.writer import Writer

GENERATOR = Path(__file__).resolve().parents[3] / "fixtures/bags/generate.py"
BASE = 1_700_000_000_000_000_000
SECOND = 1_000_000_000


@pytest.fixture(scope="module")
def recordings(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("replay-tf")
    generate = runpy.run_path(str(GENERATOR))["generate_signal_recording"]
    generate(path, fault=True)
    generate(path, fault=False)
    return path


@pytest.mark.parametrize("suffix", [".mcap", "_sqlite"])
def test_bag_tf_topology_and_opt_in_transform_age(
    recordings: Path, tmp_path: Path, suffix: str
) -> None:
    bag = index_bag(recordings / f"signals_fault{suffix}", tmp_path / "cache")
    [first, second] = replay_bag(bag, end_ns=BASE + 2 * SECOND)
    frames = {frame.id: frame for frame in second.snapshot.tf.frames}
    assert frames["camera"].parent == "base_link"
    assert frames["camera"].is_static
    assert frames["camera"].observed_topics == ["/tf_static"]
    assert frames["laser"].parent == "alternate"
    assert frames["laser"].conflicts == ["base_link"]
    assert frames["laser"].rate_hz == pytest.approx(10)
    assert frames["laser"].age_ms is None
    assert "transform_clock" in second.missing_evidence
    assert "tf_history" not in second.missing_evidence
    assert "endpoint_graph" in second.missing_evidence
    assert "node_clock_domains" in second.missing_evidence
    assert second.snapshot.rmw == "unknown" and second.snapshot.nodes == []
    assert not second.snapshot.env["domain_id_known"]
    [conflict] = [item for item in first.findings if item.rule_id == "TF-004"]
    assert conflict.evidence[-1].payload == {
        "bag_id": bag.bag_id,
        "topic": None,
        "start_ns": BASE,
        "end_ns": BASE + SECOND - 1,
    }
    assert not {"TF-003", "TF-005"} & {item.rule_id for item in second.findings}

    _, timed = replay_bag(
        bag, end_ns=BASE + 2 * SECOND, use_log_time_as_header_clock=True
    )
    assert "transform_clock" not in timed.missing_evidence
    assert "node_clock_domains" in timed.missing_evidence
    assert any(item.rule_id == "TF-003" for item in timed.findings)

    healthy = index_bag(recordings / f"signals_healthy{suffix}", tmp_path / "cache")
    for frame in replay_bag(healthy, use_log_time_as_header_clock=True):
        assert frame.snapshot.tf.frames
        assert all(
            not item.rule_id.startswith("TF-") or item.severity == "info"
            for item in frame.findings
        )


def test_replay_uses_fresh_companion_tf_and_falls_back_to_the_recording(
    recordings: Path, tmp_path: Path
) -> None:
    bag = index_bag(recordings / "signals_fault.mcap", tmp_path / "cache")
    observed = Snapshot(
        ts=datetime.fromtimestamp((BASE + SECOND) // SECOND, timezone.utc),
        ros_distro="jazzy",
        rmw="rmw_cyclonedds_cpp",
        domain_id=42,
        source_id="fixture",
    )
    capture = tmp_path / "graph.jsonl"
    capture.write_text(observed.model_dump_json() + "\n")
    paired, unpaired = replay_bag(
        bag,
        end_ns=BASE + 2 * SECOND,
        graph_capture=capture,
        graph_max_age_ns=1,
    )
    assert not paired.snapshot.tf.frames
    assert not any(item.rule_id == "TF-004" for item in paired.findings)
    assert paired.snapshot.rmw == observed.rmw
    assert unpaired.snapshot.rmw == "unknown"
    assert any(item.rule_id == "TF-004" for item in unpaired.findings)


def test_replay_respects_topic_and_start_filters(
    recordings: Path, tmp_path: Path
) -> None:
    bag = index_bag(recordings / "signals_fault.mcap", tmp_path / "cache")
    [filtered] = replay_bag(bag, end_ns=BASE + SECOND, topics=["/localization"])
    assert filtered.snapshot.tf.frames == []
    assert "tf_history" in filtered.missing_evidence
    [late] = replay_bag(bag, start_ns=BASE + 300_000_000, end_ns=BASE + SECOND)
    assert [frame.id for frame in late.snapshot.tf.frames] == ["laser"]


@pytest.mark.parametrize(
    "payload",
    [
        b"short",
        b"\x00\x01\x00\x00" + b"\xff" * 4,
        b"x" * (65_536 + 1),
    ],
)
def test_unreadable_recorded_tf_does_not_become_frame_evidence(
    tmp_path: Path, payload: bytes
) -> None:
    path = tmp_path / "unreadable.mcap"
    with path.open("wb") as stream:
        writer = Writer(stream)
        writer.start(profile="ros2", library="RosLens replay TF fixture")
        schema = writer.register_schema(
            name="tf2_msgs/msg/TFMessage",
            encoding="ros2msg",
            data=b"geometry_msgs/TransformStamped[] transforms\n",
        )
        channel = writer.register_channel(
            topic="/tf", message_encoding="cdr", schema_id=schema
        )
        writer.add_message(channel, BASE, payload, BASE)
        writer.finish()
    [frame] = replay_bag(index_bag(path, tmp_path / "cache"))
    assert frame.snapshot.tf.frames == []
    assert "tf_history" in frame.missing_evidence
    assert "complete_tf_history" in frame.missing_evidence
