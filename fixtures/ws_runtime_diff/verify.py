"""Check all workspace diff categories with real ROS endpoints."""

import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import rclpy
from declared.probe import Sensor, Standby, make_signal
from lens_core.models import Snapshot
from lens_workspace import compare_runtime, extract_code_graph, scan_workspace
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy
from std_msgs.msg import Int64, String

WORKSPACE = Path(__file__).resolve().parent / "declared"


def capture() -> Snapshot:
    with TemporaryDirectory(prefix="roslens-runtime-diff-") as directory:
        output = Path(directory) / "snapshot.json"
        subprocess.run(
            [
                sys.executable,
                "-m",
                "lens_agent.snapshot",
                "--source-id",
                "runtime-diff",
                "--discovery-seconds",
                "8",
                "--output",
                str(output),
            ],
            check=True,
            timeout=20,
        )
        return Snapshot.model_validate_json(output.read_bytes())


def main() -> None:
    graph = extract_code_graph(scan_workspace(WORKSPACE))
    rclpy.init()
    nodes: list[Node] = []
    try:
        nodes.extend(
            [Sensor(), make_signal(), Standby(), Node("sensor", namespace="/spare")]
        )
        baseline = capture()
        healthy = compare_runtime(graph, baseline)
        assert {
            (match.runtime_fqn, match.method, match.score) for match in healthy.matches
        } == {
            ("/fleet/sensor", "name", 1.0),
            ("/fleet/signal", "name", 1.0),
            ("/fleet/standby", "name", 1.0),
        }, healthy
        assert healthy.runtime_only == ("/spare/sensor",), healthy
        assert not (healthy.code_only or healthy.ambiguities or healthy.mismatches), (
            healthy
        )
        for node in nodes:
            node.destroy_node()
        nodes.clear()

        sensor = Node("sensor", namespace="/fleet")
        nodes.append(sensor)
        sensor.create_publisher(
            String,
            "state",
            QoSProfile(depth=10, reliability=ReliabilityPolicy.BEST_EFFORT),
        )
        sensor.create_publisher(Int64, "status", 10)
        renamed = Node("renamed", namespace="/fleet")
        nodes.append(renamed)
        renamed.create_publisher(String, "position", 10)
        renamed.create_publisher(String, "velocity", 10)
        nodes.append(Node("external", namespace="/fleet"))
        observed = capture()
        drift = compare_runtime(graph, observed)
        assert {
            (match.runtime_fqn, match.method, match.score) for match in drift.matches
        } == {
            ("/fleet/sensor", "name", 1.0),
            ("/fleet/renamed", "topic_overlap", 1.0),
        }, drift
        assert [item.name for item in drift.code_only] == ["/fleet/standby"], drift
        assert drift.runtime_only == ("/fleet/external",), drift
        assert not drift.ambiguities, drift
        assert {
            (item.runtime_fqn, item.topic, item.field, item.expected, item.observed)
            for item in drift.mismatches
        } == {
            ("/fleet/renamed", None, "name", "/fleet/signal", ("/fleet/renamed",)),
            ("/fleet/sensor", "/fleet/optional", "endpoint", "/fleet/optional", ()),
            (
                "/fleet/sensor",
                "/fleet/state",
                "qos.reliability",
                "reliable",
                ("best_effort",),
            ),
            (
                "/fleet/sensor",
                "/fleet/status",
                "type",
                "std_msgs/msg/String",
                ("std_msgs/msg/Int64",),
            ),
        }, drift
        print(
            f"{observed.rmw}: exact namespace join, unrelated sibling and all four injected mismatch fields matched"
        )
    finally:
        for node in nodes:
            node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
