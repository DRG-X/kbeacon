from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from lens_core.models import (
    Action,
    ClockJump,
    Endpoint,
    HeaderSample,
    LogEntry,
    Node,
    QoS,
    Snapshot,
    TfFrame,
    TfSnapshot,
    Topic,
    TopicStats,
)
from lens_core.rules import evaluate_snapshot
from lens_core.rules.context import RuleConfig


def fixture() -> Snapshot:
    return Snapshot(
        source_id="m2-fixture",
        ts=datetime(2026, 11, 30, tzinfo=timezone.utc),
        ros_distro="jazzy",
        rmw="fixture",
        domain_id=1,
    )


def diagnose(rule: str, nodes: list[Node]):
    snapshot = fixture()
    snapshot.nodes = nodes
    return [
        finding for finding in evaluate_snapshot(snapshot) if finding.rule_id == rule
    ]


def test_missing_action_server_requires_a_matching_type() -> None:
    action = Action(name="/plan", types=["example_interfaces/action/Fibonacci"])
    client = Node(fqn="/client", name="client", namespace="/", action_clients=[action])
    server = Node(fqn="/server", name="server", namespace="/", action_servers=[action])
    [finding] = diagnose("GRAPH-009", [client])
    assert finding.severity == "info" and finding.entities == ["/plan", "/client"]
    assert diagnose("GRAPH-009", [client, server]) == []

    server.action_servers[0] = action.model_copy(
        update={"types": ["other/action/Test"]}
    )
    [mismatch] = diagnose("GRAPH-009", [client, server])
    assert "other/action/Test" in str(mismatch.evidence[0].payload)
    server.action_servers[0] = action.model_copy(update={"types": []})
    assert diagnose("GRAPH-009", [client, server]) == []


def test_mixed_publisher_profiles_require_two_observed_policy_values() -> None:
    def publisher(
        name: str, qos: QoS, message_type: str = "std_msgs/msg/String"
    ) -> Node:
        return Node(
            fqn=f"/{name}",
            name=name,
            namespace="/",
            endpoints=[
                Endpoint(
                    node_fqn=f"/{name}",
                    topic="/updates",
                    type=message_type,
                    kind="pub",
                    gid=name,
                    qos=qos,
                )
            ],
        )

    reliable = publisher(
        "reliable", QoS(reliability="reliable", history="keep_last", depth=8)
    )

    confirmed = publisher(
        "best_effort", QoS(reliability="best_effort", history="keep_last", depth=4)
    )
    unknown = publisher("unknown", QoS())
    [finding] = diagnose("QOS-008", [reliable, confirmed, unknown])
    assert finding.severity == "info"
    assert finding.evidence[0].payload == {
        "topic": "/updates",
        "type": "std_msgs/msg/String",
        "differing_policies": {
            "depth": [4, 8],
            "reliability": ["best_effort", "reliable"],
        },
    }
    assert diagnose("QOS-008", [reliable, unknown]) == []
    assert (
        diagnose(
            "QOS-008",
            [
                reliable,
                publisher(
                    "other", QoS(reliability="best_effort"), "std_msgs/msg/Int32"
                ),
            ],
        )
        == []
    )


def test_tf_lookup_logs_preserve_frame_order_and_exact_printed_delta() -> None:
    snapshot = fixture()
    msg = (
        "Lookup would require extrapolation into the future.  "
        "Requested time 1700000000.100001 but the latest data is at time 1700000000.100000, "
        "when looking up transform from frame [base] to frame [map]"
    )
    healthy = LogEntry(
        ts=snapshot.ts, node="/listener", level="warning", message="TF buffer ready"
    )
    issue = LogEntry(ts=snapshot.ts, node="/listener", level="warning", message=msg)
    missing = LogEntry(
        ts=snapshot.ts,
        node="/listener",
        level="error",
        message='"unknown" passed to lookupTransform argument source_frame does not exist. ',
    )
    stale = issue.model_copy(update={"ts": snapshot.ts - timedelta(seconds=11)})
    snapshot.logs = [stale, healthy]
    assert not any(item.rule_id == "TF-008" for item in evaluate_snapshot(snapshot))

    snapshot.logs += [issue, missing]
    timed, unknown = [
        item for item in evaluate_snapshot(snapshot) if item.rule_id == "TF-008"
    ]
    assert timed.entities == ["/listener", "base", "map"]
    assert timed.evidence[0].payload == {
        "requested_seconds": "1700000000.100001",
        "available_seconds": "1700000000.100000",
        "requested_minus_available_ms": "0.001000",
        "frames": ["base", "map"],
        "reason": "extrapolation_future",
        "message": msg,
        "ts": snapshot.ts.isoformat(),
    }
    assert unknown.entities == ["/listener", "unknown"]


@pytest.mark.parametrize(
    ("requested", "direction", "delta"),
    [
        ("1700000000.005000", "future", 5),
        ("1699999999.995000", "past", -5),
        ("1700000000.000000", "unknown", 0),
    ],
)
def test_tf_lookup_with_one_cached_transform(
    requested: str, direction: str, delta: int
) -> None:
    snapshot = fixture()
    snapshot.logs = [
        LogEntry(
            ts=snapshot.ts,
            node="/listener",
            level="warning",
            message=(
                f"Lookup would require extrapolation at time {requested}, but only "
                "time 1700000000.000000 is in the buffer, when looking up transform "
                "from frame [base] to frame [map]"
            ),
        )
    ]
    [finding] = [
        item for item in evaluate_snapshot(snapshot) if item.rule_id == "TF-008"
    ]
    evidence = finding.evidence[0].payload
    assert isinstance(evidence, dict)
    assert finding.entities == ["/listener", "base", "map"]
    assert evidence["reason"] == f"extrapolation_{direction}"
    assert Decimal(str(evidence["requested_minus_available_ms"])) == delta


def test_tf_traffic_requires_a_high_rate_or_comparable_bandwidth() -> None:
    def topic(name: str, hz: float, bytes_per_s: float, seconds: float) -> Topic:
        return Topic(
            name=name,
            types=["tf2_msgs/msg/TFMessage"],
            stats=TopicStats(
                topic=name,
                window_s=seconds,
                hz_avg=hz,
                hz_min=hz,
                hz_max=hz,
                jitter_cv=0,
                bw_bytes_s=bytes_per_s,
                msg_count=round(hz * seconds),
                last_msg_age_ms=1,
                monitor_mode="rate_only",
            ),
        )

    snapshot = fixture()
    snapshot.topics = [topic("/tf", 1000, 900, 10), topic("/other", 5, 100, 1)]
    assert not any(item.rule_id == "TF-009" for item in evaluate_snapshot(snapshot))
    snapshot.topics[0] = topic("/tf", 1001, 900, 10)
    assert any(item.rule_id == "TF-009" for item in evaluate_snapshot(snapshot))
    snapshot.topics = [topic("/tf", 10, 900, 10), topic("/other", 5, 100, 10)]
    [finding] = [
        item for item in evaluate_snapshot(snapshot) if item.rule_id == "TF-009"
    ]
    assert finding.entities == ["/tf"]
    assert isinstance(finding.evidence[0].payload, dict)
    assert finding.evidence[0].payload["share"] == 0.9


def test_frame_spelling_preserves_legitimate_robot_prefixes() -> None:
    snapshot = fixture()
    snapshot.tf = TfSnapshot(
        frames=[
            TfFrame(id="robot1/base", parent="map", is_static=True),
            TfFrame(id="robot2/base", parent="map", is_static=True),
        ]
    )
    assert not any(item.rule_id == "TF-010" for item in evaluate_snapshot(snapshot))

    snapshot.tf.frames.append(
        TfFrame(id="Map", parent="/slash_prefixed", is_static=True)
    )
    assert [
        item.entities
        for item in evaluate_snapshot(snapshot)
        if item.rule_id == "TF-010"
    ] == [["/slash_prefixed"], ["Map", "map"]]


def test_frame_prefix_drift_needs_an_unambiguous_request_and_candidate() -> None:
    snapshot = fixture()
    snapshot.tf.frames = [TfFrame(id="base", parent="map", is_static=False)]
    settings = RuleConfig(required_frames=frozenset({"robot1/base"}))

    def findings(settings: RuleConfig | None = None):
        return [
            item
            for item in evaluate_snapshot(snapshot, settings=settings)
            if item.rule_id == "TF-010"
        ]

    assert findings() == []
    [configured] = findings(settings)
    assert configured.entities == ["robot1/base", "base"]
    assert configured.confidence < 1
    assert configured.evidence[0].payload == {
        "reason": "prefix_drift",
        "expected_frame": "robot1/base",
        "observed_frame": "base",
        "header_topics": [],
        "configured_frame": True,
    }

    stats = TopicStats(
        topic="/pose",
        window_s=10,
        hz_avg=1,
        hz_min=1,
        hz_max=1,
        jitter_cv=0,
        bw_bytes_s=200,
        msg_count=10,
        last_msg_age_ms=1,
        monitor_mode="header_latency",
        header_samples=[HeaderSample(frame_id="robot1/base", stamp_ns=0)],
    )
    snapshot.topics = [
        Topic(name="/pose", types=["geometry_msgs/msg/PoseStamped"], stats=stats)
    ]
    [observed] = findings()
    assert observed.entities == configured.entities
    assert isinstance(observed.evidence[0].payload, dict)
    assert observed.evidence[0].payload["header_topics"] == ["/pose"]
    assert not observed.evidence[0].payload["configured_frame"]

    snapshot.tf.frames.append(TfFrame(id="robot2/base", parent="map", is_static=False))
    assert findings() == []
    snapshot.tf.frames.pop()
    assert findings(RuleConfig(required_frames=frozenset({"robot2/base"}))) == []
    snapshot.tf.frames[0].id = "robot1/base"
    assert findings() == []


def test_recent_error_and_observed_disappearance_are_both_required() -> None:
    snapshot = fixture()
    peer = Node(fqn="/peer", name="peer", namespace="/")
    snapshot.nodes = [peer]
    missing = snapshot.ts - timedelta(seconds=1)
    failure = LogEntry(
        ts=missing - timedelta(seconds=1),
        node="/worker",
        level="error",
        message="Unable to continue processing",
    )
    unrelated = failure.model_copy(update={"node": "/other"})
    stale = failure.model_copy(update={"ts": missing - timedelta(seconds=6)})
    after = failure.model_copy(update={"ts": snapshot.ts})
    warning = failure.model_copy(update={"level": "warning"})
    snapshot.observations.disappeared_since = {"/worker": missing}
    snapshot.logs = [unrelated, stale, after, warning]
    assert not any(item.rule_id == "LOG-003" for item in evaluate_snapshot(snapshot))

    snapshot.logs.append(failure)
    [finding] = [
        item for item in evaluate_snapshot(snapshot) if item.rule_id == "LOG-003"
    ]
    assert finding.severity == "error"
    assert finding.entities == ["/worker"]
    assert finding.evidence[0].payload == {
        "node": "/worker",
        "disappeared_at": missing.isoformat(),
        "log_at": failure.ts.isoformat(),
        "level": "error",
        "message": failure.message,
    }

    snapshot.nodes.append(Node(fqn="/worker", name="worker", namespace="/"))
    assert not any(item.rule_id == "LOG-003" for item in evaluate_snapshot(snapshot))


def test_observed_backward_clock_jump_has_exact_nanosecond_delta() -> None:
    snapshot = fixture()
    snapshot.clock.clock_present = True
    assert not any(item.rule_id == "TIME-003" for item in evaluate_snapshot(snapshot))
    observed = snapshot.ts - timedelta(seconds=1)
    event = ClockJump(
        previous_ns="1700000000000000011",
        current_ns="1700000000000000001",
        observed_at=observed,
    )
    snapshot.clock.backward_jump = event
    [finding] = [
        item for item in evaluate_snapshot(snapshot) if item.rule_id == "TIME-003"
    ]
    assert finding.entities == ["/clock"]
    assert finding.evidence[0].payload == {
        "previous_ns": "1700000000000000011",
        "current_ns": "1700000000000000001",
        "delta_ns": "-10",
        "observed_at": observed.isoformat(),
    }
    snapshot.clock.backward_jump = event.model_copy(
        update={"observed_at": snapshot.ts - timedelta(seconds=11)}
    )
    assert not any(item.rule_id == "TIME-003" for item in evaluate_snapshot(snapshot))
