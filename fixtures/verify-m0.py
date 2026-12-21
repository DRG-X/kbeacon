"""Validate one real snapshot from the isolated ROS fixture suite."""

import os
import sys
from pathlib import Path

from lens_core.models import Snapshot
from lens_core.rules import evaluate_snapshot


def main() -> None:
    _, scenario, path = sys.argv
    snapshot = Snapshot.model_validate_json(Path(path).read_bytes())
    nodes = {node.fqn for node in snapshot.nodes}
    assert "/_lens_agent" not in nodes
    assert snapshot.ros_distro == os.environ["ROS_DISTRO"]
    assert snapshot.rmw == os.environ["RMW_IMPLEMENTATION"]
    assert snapshot.domain_id == int(os.environ["ROS_DOMAIN_ID"])
    endpoints = [endpoint for node in snapshot.nodes for endpoint in node.endpoints]
    qos_findings = [
        finding
        for finding in evaluate_snapshot(snapshot)
        if finding.rule_id == "QOS-001"
    ]

    if scenario == "healthy":
        assert {"/talker", "/listener"} <= nodes, sorted(nodes)
        assert {
            endpoint.kind for endpoint in endpoints if endpoint.topic == "/chatter"
        } == {
            "pub",
            "sub",
        }
        assert qos_findings == []
    elif scenario == "qos_001":
        profiles = {
            (endpoint.kind, endpoint.qos.reliability)
            for endpoint in endpoints
            if endpoint.topic == "/fixture_qos"
        }
        assert profiles == {("pub", "best_effort"), ("sub", "reliable")}, profiles
        [finding] = qos_findings
        assert finding.severity == "error"
        assert {
            "/fixture_qos",
            "/fixture_qos_publisher",
            "/fixture_qos_subscriber",
        } <= set(finding.entities)
        assert any(evidence.kind == "table" for evidence in finding.evidence)
    elif scenario == "graph_001":
        [endpoint] = [
            endpoint for endpoint in endpoints if endpoint.topic == "/fixture_missing"
        ]
        assert endpoint.kind == "sub"
        assert endpoint.node_fqn == "/fixture_unmatched_subscriber"
    elif scenario == "tf_003":
        assert all(
            endpoint.kind == "pub" for endpoint in endpoints if endpoint.topic == "/tf"
        )
        [frame] = [frame for frame in snapshot.tf.frames if frame.id == "fixture_base"]
        assert frame.parent == "fixture_odom"
        assert not frame.is_static
        assert frame.rate_hz is not None and frame.rate_hz > 0, frame
        assert frame.age_ms is not None and frame.age_ms > max(
            1000, 5000 / frame.rate_hz
        ), frame
    else:
        raise ValueError(f"Unknown fixture {scenario!r}")
    print(f"{scenario}: recorded and verified {len(nodes)} ROS nodes")


if __name__ == "__main__":
    main()
