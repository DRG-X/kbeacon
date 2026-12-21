from datetime import datetime, timezone
from pathlib import Path

import pytest
from lens_core.models import Endpoint, Node, QoS, Snapshot
from lens_core.rules import evaluate_snapshot


def snapshot(*endpoints: Endpoint) -> Snapshot:
    return Snapshot(
        source_id="test",
        ts=datetime(2026, 11, 28, tzinfo=timezone.utc),
        ros_distro="jazzy",
        rmw="rmw_fastrtps_cpp",
        domain_id=42,
        nodes=[
            Node(
                fqn=fqn,
                name=fqn[1:],
                namespace="/",
                endpoints=[ep for ep in endpoints if ep.node_fqn == fqn],
            )
            for fqn in sorted({ep.node_fqn for ep in endpoints})
        ],
    )


def publisher(reliability: str) -> Endpoint:
    return Endpoint.model_validate(
        {
            "node_fqn": "/talker",
            "topic": "/chatter",
            "type": "std_msgs/msg/String",
            "kind": "pub",
            "gid": "01",
            "qos": {"reliability": reliability},
        }
    )


def subscriber(message_type: str = "std_msgs/msg/String") -> Endpoint:
    return Endpoint(
        node_fqn="/listener",
        topic="/chatter",
        type=message_type,
        kind="sub",
        gid="02",
        qos=QoS(reliability="reliable"),
    )


def test_error_includes_entities_and_compatibility_evidence():
    source = snapshot(publisher("best_effort"), subscriber())
    [finding] = evaluate_snapshot(
        Snapshot.model_validate_json(source.model_dump_json())
    )
    assert finding.rule_id == "QOS-001"
    assert finding.severity == "error"
    assert finding.entities == ["/chatter", "/listener", "/talker"]
    assert finding.confidence == 1.0
    assert finding.first_seen == source.ts
    assert finding.fixes
    [comparison] = finding.evidence[0].payload
    assert comparison["deadline"] == "unknown"
    assert comparison["offered_qos"]["reliability"] == "best_effort"
    expected = {
        "publisher": "/talker",
        "publisher_gid": "01",
        "offered": "best_effort",
        "subscriber": "/listener",
        "subscriber_gid": "02",
        "requested": "reliable",
        "publisher_type": "std_msgs/msg/String",
        "subscriber_type": "std_msgs/msg/String",
        "reliability": "incompatible",
    }
    assert all(comparison[key] == value for key, value in expected.items())


def test_compatible_unknown_and_different_types_stay_silent():
    assert not evaluate_snapshot(snapshot(publisher("reliable"), subscriber()))
    assert not evaluate_snapshot(snapshot(publisher("unknown"), subscriber()))
    assert all(
        finding.rule_id != "QOS-001"
        for finding in evaluate_snapshot(
            snapshot(publisher("best_effort"), subscriber("std_msgs/msg/Int32"))
        )
    )


def test_each_publisher_subscriber_pair_is_included_and_fingerprint_is_stable():
    bad = publisher("best_effort")
    good = publisher("reliable").model_copy(update={"gid": "03"})
    [finding] = [
        item
        for item in evaluate_snapshot(snapshot(bad, good, subscriber()))
        if item.rule_id == "QOS-001"
    ]
    [reordered] = [
        item
        for item in evaluate_snapshot(snapshot(subscriber(), good, bad))
        if item.rule_id == "QOS-001"
    ]
    assert finding == reordered
    assert isinstance(finding.evidence[0].payload, list)
    assert len(finding.evidence[0].payload) == 2


@pytest.mark.parametrize(
    ("scenario", "expected_entities"),
    [
        ("healthy", []),
        (
            "qos_001",
            [["/fixture_qos", "/fixture_qos_publisher", "/fixture_qos_subscriber"]],
        ),
    ],
)
def test_recorded_jazzy_graph(scenario, expected_entities):
    snapshots = Path(__file__).resolve().parents[3] / "fixtures" / "snapshots"
    path = snapshots / f"jazzy-fastrtps-{scenario}.json"
    recorded = Snapshot.model_validate_json(path.read_bytes())
    assert recorded.ros_distro == "jazzy"
    assert recorded.rmw == "rmw_fastrtps_cpp"
    assert [
        finding.entities
        for finding in evaluate_snapshot(recorded)
        if finding.rule_id == "QOS-001"
    ] == expected_entities
