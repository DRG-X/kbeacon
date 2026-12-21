"""Compare live findings and bag replay for paired disposable ROS captures."""

import argparse
import base64
import json
from pathlib import Path

from lens_bags import index_bag, replay_bag
from lens_core.models import Snapshot
from lens_core.rules import evaluate_snapshot
from mcap.writer import CompressionType, Writer
from rosbags.typesys import Stores, get_typestore

TYPES = {"/replay_paired": "std_msgs/msg/String", "/tf": "tf2_msgs/msg/TFMessage"}


def signature(finding) -> tuple[str, tuple[str, ...]]:
    return finding.rule_id, tuple(finding.entities)


def verify(products: Path, scenario: str) -> dict:
    bag_path = products / f"{scenario}.mcap"
    graph_path = products / f"{scenario}.graph.jsonl"
    raw_path = products / f"{scenario}.jsonl"
    schemas = get_typestore(Stores.ROS2_JAZZY)
    live_findings = set()
    snapshots = 0
    messages = 0

    with (
        bag_path.open("wb") as stream,
        raw_path.open(encoding="utf-8") as capture,
        graph_path.open("w", encoding="utf-8") as companion,
    ):
        writer = Writer(stream, compression=CompressionType.NONE)
        writer.start(profile="ros2")
        channels = {}
        for topic, type_name in TYPES.items():
            definition, _ = schemas.generate_msgdef(type_name)
            schema_id = writer.register_schema(
                type_name, "ros2msg", definition.encode()
            )
            channels[topic] = writer.register_channel(topic, "cdr", schema_id)
        for line in capture:
            event = json.loads(line)
            if "snapshot" in event:
                snapshot = Snapshot.model_validate(event["snapshot"])
                companion.write(snapshot.model_dump_json() + "\n")
                live_findings.update(
                    signature(item) for item in evaluate_snapshot(snapshot)
                )
                snapshots += 1
                continue
            timestamp = event["timestamp_ns"]
            writer.add_message(
                channels[event["topic"]],
                timestamp,
                base64.b64decode(event["data"], validate=True),
                timestamp,
            )
            messages += 1
        writer.finish()

    bag = index_bag(bag_path, products / "index")
    paired_frames = tuple(
        replay_bag(bag, graph_capture=graph_path, step_ns=200_000_000)
    )
    replayed_findings = {
        signature(finding) for frame in paired_frames for finding in frame.findings
    }
    active = {"QOS-001", "TF-004"}
    live_targeted = {item for item in live_findings if item[0] in active}
    replay_targeted = {item for item in replayed_findings if item[0] in active}
    defaults = tuple(replay_bag(bag))
    assert snapshots >= 3 and messages >= 20
    assert any("graph_capture" in frame.snapshot.env for frame in paired_frames)
    assert all("graph_capture" not in frame.snapshot.env for frame in defaults)
    bag_only = {item.rule_id for frame in defaults for item in frame.findings}
    assert "QOS-001" not in bag_only
    assert ("TF-004" in bag_only) == (scenario == "fault")
    assert live_targeted == replay_targeted
    assert {item[0] for item in live_targeted} == (
        active if scenario == "fault" else set()
    )
    matched = len(live_findings & replayed_findings)
    assert matched * 100 >= len(live_findings) * 95, (
        f"Replay missed live findings: {sorted(live_findings - replayed_findings)}"
    )
    return {
        "scenario": scenario,
        "messages": messages,
        "snapshots": snapshots,
        "observed_live": sorted(live_findings),
        "replayed": sorted(replayed_findings),
        "matched_live_count": matched,
        "live_count": len(live_findings),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("products", type=Path)
    args = parser.parse_args()
    print(
        json.dumps(
            [verify(args.products, name) for name in ("healthy", "fault")], indent=2
        )
    )
