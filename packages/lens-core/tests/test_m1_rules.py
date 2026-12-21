from datetime import datetime, timedelta, timezone

import pytest
from lens_core.models import Endpoint, Node, Snapshot
from lens_core.rules import evaluate_snapshot
from lens_core.rules.context import LogSignature, RuleConfig

NOW = datetime(2026, 11, 28, tzinfo=timezone.utc)


def snapshot(**data: object) -> Snapshot:
    return Snapshot.model_validate(
        {
            "source_id": "m1-test",
            "ts": NOW,
            "ros_distro": "jazzy",
            "rmw": "rmw_fastrtps_cpp",
            "domain_id": 42,
            **data,
        }
    )


def node(name: str, *endpoints: Endpoint, **data: object) -> Node:
    namespace, base = name.rsplit("/", 1)
    return Node.model_validate(
        {
            "fqn": name,
            "name": base,
            "namespace": namespace or "/",
            "endpoints": list(endpoints),
            **data,
        }
    )


def endpoint(
    kind: str,
    node_name: str,
    topic: str,
    message_type: str = "std_msgs/msg/String",
    **qos: object,
) -> Endpoint:
    return Endpoint.model_validate(
        {
            "kind": kind,
            "node_fqn": node_name,
            "topic": topic,
            "type": message_type,
            "gid": f"{kind}:{node_name}:{topic}",
            "qos": qos,
        }
    )


def findings(rule: str, source: Snapshot, settings: RuleConfig | None = None):
    return [
        finding
        for finding in evaluate_snapshot(source, settings=settings)
        if finding.rule_id == rule
    ]


def test_graph_001_needs_observed_duration_and_identifies_remap_candidate():
    nodes = [
        node("/listener", endpoint("sub", "/listener", "/cmd_vel")),
        node("/driver", endpoint("pub", "/driver", "/robot/cmd_vel")),
    ]
    assert findings("GRAPH-001", snapshot(nodes=nodes)) == []
    assert (
        findings(
            "GRAPH-001",
            snapshot(
                nodes=nodes,
                observations={
                    "unpublished_since": {"/cmd_vel": NOW - timedelta(seconds=10)}
                },
            ),
        )
        == []
    )
    [finding] = findings(
        "GRAPH-001",
        snapshot(
            nodes=nodes,
            observations={
                "unpublished_since": {"/cmd_vel": NOW - timedelta(seconds=11)}
            },
        ),
    )
    assert finding.severity == "error"
    assert finding.entities == ["/cmd_vel", "/listener"]
    assert "/robot/cmd_vel" in str(finding.evidence[0].payload)


def test_graph_002_excludes_default_fire_and_forget_topics_and_respects_threshold():
    nodes = [
        node(
            "/driver",
            *[endpoint("pub", "/driver", topic) for topic in ("/debug", "/rosout")],
        )
    ]
    observations = {
        "unsubscribed_since": {
            topic: NOW - timedelta(seconds=31) for topic in ("/debug", "/rosout")
        }
    }
    [finding] = findings("GRAPH-002", snapshot(nodes=nodes, observations=observations))
    assert finding.entities == ["/debug", "/driver"]
    assert (
        findings(
            "GRAPH-002",
            snapshot(nodes=nodes, observations=observations),
            RuleConfig(unsubscribed_s=35),
        )
        == []
    )


def test_graph_002_requires_observed_action_server_and_protocol_type_to_ignore_outputs():
    status_type = "action_msgs/msg/GoalStatusArray"
    nodes = [
        node(
            "/nav",
            endpoint("pub", "/nav", "/dock/_action/status", status_type),
            endpoint(
                "pub",
                "/nav",
                "/dock/_action/feedback",
                "nav2_msgs/action/Dock_FeedbackMessage",
            ),
            endpoint("pub", "/nav", "/task/_action/status", status_type),
            endpoint("pub", "/nav", "/clear/_action/feedback"),
            action_servers=[
                {"name": "/dock", "types": ["nav2_msgs/action/Dock"]},
                {"name": "/clear", "types": ["nav2_msgs/action/Clear"]},
            ],
        ),
    ]
    observations = {
        "unsubscribed_since": {
            item.topic: NOW - timedelta(seconds=31) for item in nodes[0].endpoints
        }
    }
    data = snapshot(nodes=nodes, observations=observations)
    assert {item.entities[0] for item in findings("GRAPH-002", data)} == {
        "/task/_action/status",
        "/clear/_action/feedback",
    }
    unrelated = node(
        "/unrelated", endpoint("pub", "/unrelated", "/dock/_action/status", status_type)
    )
    mixed = snapshot(nodes=[*nodes, unrelated], observations=observations)
    assert any(
        "/dock/_action/status" in item.entities for item in findings("GRAPH-002", mixed)
    )


def test_graph_003_and_004_compare_message_types_and_names():
    nodes = [
        node(
            "/driver",
            endpoint("pub", "/driver", "/laser/scan"),
            endpoint("pub", "/driver", "/state"),
        ),
        node(
            "/consumer",
            endpoint("sub", "/consumer", "/lasre/scan"),
            endpoint("sub", "/consumer", "/state", "std_msgs/msg/Int32"),
        ),
    ]
    [mismatch] = findings("GRAPH-003", snapshot(nodes=nodes))
    [near] = findings("GRAPH-004", snapshot(nodes=nodes))
    assert mismatch.entities == ["/state", "/consumer", "/driver"]
    assert near.entities == ["/laser/scan", "/lasre/scan"]
    assert near.confidence < 1
    healthy = snapshot(
        nodes=[
            node("/driver", endpoint("pub", "/driver", "/state")),
            node("/consumer", endpoint("sub", "/consumer", "/state")),
        ]
    )
    assert findings("GRAPH-003", healthy) == findings("GRAPH-004", healthy) == []


def test_graph_004_ignores_distinct_ros_action_protocol_topics():
    action_status_type = "action_msgs/msg/GoalStatusArray"
    source = snapshot(
        nodes=[
            node(
                "/navigation",
                endpoint(
                    "pub", "/navigation", "/navigate/_action/status", action_status_type
                ),
            ),
            node(
                "/client",
                endpoint(
                    "sub", "/client", "/backup/_action/status", action_status_type
                ),
            ),
        ]
    )
    assert findings("GRAPH-004", source) == []


def test_graph_005_counts_duplicate_names_and_distinguishes_namespaces():
    [finding] = findings(
        "GRAPH-005", snapshot(nodes=[node("/arm/driver"), node("/arm/driver")])
    )
    assert finding.entities == ["/arm/driver"]
    assert (
        findings(
            "GRAPH-005", snapshot(nodes=[node("/arm/driver"), node("/base/driver")])
        )
        == []
    )


def test_graph_006_checks_mux_on_configured_command_route():
    competing = [
        node(name, endpoint("pub", name, "/cmd_vel"))
        for name in ("/teleop", "/planner")
    ]
    [finding] = findings("GRAPH-006", snapshot(nodes=[*competing, node("/twist_mux")]))
    assert finding.entities == ["/cmd_vel", "/planner", "/teleop"]
    mux = node("/twist_mux", endpoint("sub", "/twist_mux", "/cmd_vel"))
    assert findings("GRAPH-006", snapshot(nodes=[*competing, mux])) == []
    assert (
        findings(
            "GRAPH-006",
            snapshot(nodes=competing),
            RuleConfig(command_topics=frozenset()),
        )
        == []
    )


def test_graph_007_requires_consecutive_parameter_failures_on_present_node():
    nodes = [node("/driver"), node("/controller")]
    source = snapshot(
        nodes=nodes,
        observations={
            "parameter_service_timeouts": {"/driver": 3, "/controller": 2, "/gone": 9}
        },
    )
    [finding] = findings("GRAPH-007", source)
    assert finding.entities == ["/driver"]
    assert "suspect" in finding.summary.lower()


def test_graph_008_requires_service_client_and_continuous_server_absence():
    service = {"name": "/plan", "types": ["nav_msgs/srv/GetPlan"]}
    client = node("/controller", clients=[service])
    observations = {
        "unserved_since": {
            "/plan": NOW - timedelta(seconds=11),
            "/orphan": NOW - timedelta(seconds=20),
        }
    }
    [finding] = findings(
        "GRAPH-008",
        snapshot(nodes=[client], services=[service], observations=observations),
    )
    assert finding.entities == ["/plan", "/controller"]
    assert (
        findings(
            "GRAPH-008",
            snapshot(
                nodes=[client, node("/planner", services=[service])],
                observations=observations,
            ),
        )
        == []
    )


def stats(name: str, **data: object) -> dict[str, object]:
    return {
        "topic": name,
        "window_s": 10,
        "hz_avg": 10,
        "hz_min": None,
        "hz_max": None,
        "jitter_cv": None,
        "bw_bytes_s": 100,
        "msg_count": 100,
        "last_msg_age_ms": None,
        "monitor_mode": "rate_only",
        **data,
    }


def topic(name: str, **data: object) -> dict[str, object]:
    return {
        "name": name,
        "types": ["std_msgs/msg/String"],
        "stats": stats(name, **data),
    }


def frame(name: str, parent: str | None = None, **data: object) -> dict[str, object]:
    return {"id": name, "parent": parent, "is_static": False, **data}


def test_time_001_uses_known_settings_and_time_002_requires_known_clock_absence():
    mixed = snapshot(clock={"sim_time_nodes": ["/sim"], "system_time_nodes": ["/wall"]})
    [finding] = findings("TIME-001", mixed)
    assert finding.entities == ["/sim", "/wall"]
    assert findings("TIME-002", mixed) == []
    missing = snapshot(clock={"sim_time_nodes": ["/sim"], "clock_present": False})
    [finding] = findings("TIME-002", missing)
    assert finding.entities == ["/clock", "/sim"]
    assert findings("TIME-001", missing) == []
    present = snapshot(clock={"sim_time_nodes": ["/sim"], "clock_publisher": "/gazebo"})
    assert findings("TIME-002", present) == []


def test_time_002_requires_a_publisher_of_the_clock_message_type():
    publisher = node("/publisher", endpoint("pub", "/publisher", "/clock"))
    clock = {"sim_time_nodes": ["/sim"], "clock_present": False}
    [finding] = findings("TIME-002", snapshot(clock=clock, nodes=[publisher]))
    assert finding.evidence[0].payload["observed_clock_topic_types"] == [
        "std_msgs/msg/String"
    ]
    standard = node(
        "/bridge", endpoint("pub", "/bridge", "/clock", "rosgraph_msgs/msg/Clock")
    )
    assert (
        findings("TIME-002", snapshot(clock=clock, nodes=[publisher, standard])) == []
    )


def test_time_004_compares_clock_domains_and_handles_zero_and_unknown_clock():
    samples = [
        {"frame_id": "base", "stamp_ns": 0, "clock_ns": 1},
        {"frame_id": "base", "stamp_ns": 6_000_000_000, "clock_ns": 4_000_000_000},
        {"frame_id": "base", "stamp_ns": 4_000_000_000, "clock_ns": 6_000_000_000},
        {"frame_id": "base", "stamp_ns": 1, "clock_ns": None},
        {"frame_id": "base", "stamp_ns": 4_000_000_000, "clock_ns": 5_000_000_000},
    ]
    [finding] = findings(
        "TIME-004", snapshot(topics=[topic("/state", header_samples=samples)])
    )
    assert finding.entities == ["/state"]
    assert isinstance(finding.evidence[0].payload, list)
    assert len(finding.evidence[0].payload) == 3
    assert (
        findings(
            "TIME-004", snapshot(topics=[topic("/state", header_samples=samples[3:])])
        )
        == []
    )


def test_tf_001_connected_by_parent_only_frames_and_relevant_disconnection():
    relevant = RuleConfig(root_frames=frozenset({"base", "camera"}))
    connected = snapshot(
        tf={
            "frames": [
                frame("base", "root"),
                frame("camera", "root"),
                frame("spare", "other"),
            ]
        }
    )
    disconnected = snapshot(
        tf={"frames": [frame("base", "root"), frame("camera", "other")]}
    )
    assert findings("TF-001", connected, relevant) == []
    [finding] = findings("TF-001", disconnected, relevant)
    assert finding.entities == ["base", "camera"]


def test_tf_002_recognizes_parent_only_frame_ids_and_missing_message_frame_ids():
    data = {"frames": [frame("base", "odom")]}
    headers = [{"frame_id": name, "stamp_ns": 1} for name in ("odom", "unseen", "")]
    [finding] = findings(
        "TF-002", snapshot(tf=data, topics=[topic("/scan", header_samples=headers)])
    )
    assert finding.entities == ["unseen", "/scan"]
    assert (
        findings(
            "TF-002",
            snapshot(tf=data, topics=[topic("/scan", header_samples=headers[:1])]),
        )
        == []
    )


def test_tf_003_threshold_period_static_and_required_frames():
    source = snapshot(
        tf={
            "frames": [
                frame("stale", "odom", rate_hz=10, age_ms=1001),
                frame("slow", "odom", rate_hz=1, age_ms=4999),
                frame("fixed", "odom", is_static=True, rate_hz=10, age_ms=6000),
                frame("unknown", "odom", age_ms=6000),
            ]
        }
    )
    [finding] = findings(
        "TF-003", source, RuleConfig(required_frames=frozenset({"stale"}))
    )
    assert finding.entities == ["stale", "odom"]
    assert finding.severity == "error"


def test_tf_004_005_006_007_distinguish_conflicts_future_misrouting_and_cycles():
    source = snapshot(
        tf={
            "frames": [
                frame(
                    "a",
                    "b",
                    conflicts=["c"],
                    age_ms=-101,
                    observed_topics=["/tf_static"],
                ),
                frame("b", "a", age_ms=-100, observed_topics=["/tf"], is_static=True),
                frame("s", "s", age_ms=0),
            ]
        }
    )
    assert [finding.entities for finding in findings("TF-004", source)] == [
        ["a", "b", "c"]
    ]
    assert [finding.entities for finding in findings("TF-005", source)] == [["a", "b"]]
    assert [finding.entities for finding in findings("TF-006", source)] == [
        ["a", "/tf_static"],
        ["b", "/tf"],
    ]
    assert [finding.entities for finding in findings("TF-007", source)] == [
        ["a", "b"],
        ["s"],
    ]
    healthy = snapshot(
        tf={"frames": [frame("a", "root", observed_topics=["/tf"], age_ms=1)]}
    )
    assert not any(
        findings(rule, healthy) for rule in ("TF-004", "TF-005", "TF-006", "TF-007")
    )


def test_tf_005_reports_tolerance_from_matching_publishers_as_candidate_evidence():
    parameters = [
        {"name": "global_frame_id", "value": "map", "type": "string"},
        {"name": "odom_frame_id", "value": "odom", "type": "string"},
        {"name": "transform_tolerance", "value": 1.0, "type": "double"},
    ]
    data = {"frames": [frame("odom", "map", age_ms=-886, observed_topics=["/tf"])]}
    matching = node(
        "/amcl",
        endpoint("pub", "/amcl", "/tf", "tf2_msgs/msg/TFMessage"),
        parameters=parameters,
    )
    unrelated = node(
        "/unrelated",
        endpoint("pub", "/unrelated", "/different/tf", "tf2_msgs/msg/TFMessage"),
        parameters=parameters,
    )
    [finding] = findings("TF-005", snapshot(tf=data, nodes=[matching, unrelated]))
    assert finding.severity == "warning"
    assert finding.evidence[0].payload == {
        "child": "odom",
        "parent": "map",
        "ahead_ms": 886,
        "threshold_ms": 100,
        "declared_transform_tolerances": [
            {"candidate_node": "/amcl", "tolerance_ms": 1000.0}
        ],
    }
    [control] = findings("TF-005", snapshot(tf=data, nodes=[unrelated]))
    assert control.id == finding.id
    assert "declared_transform_tolerances" not in control.evidence[0].payload


def test_perf_001_compares_configured_and_learned_baselines_and_uses_strict_threshold():
    source = snapshot(
        topics=[
            topic("/configured", hz_avg=6.9),
            topic("/learned", hz_avg=3),
            topic("/boundary", hz_avg=7),
        ]
    )
    config = RuleConfig(
        expected_rates={"/configured": 10, "/boundary": 10},
        learned_rates={"/learned": 5, "/configured": 5},
    )
    assert [finding.entities for finding in findings("PERF-001", source, config)] == [
        ["/configured"],
        ["/learned"],
    ]
    assert findings("PERF-001", source) == []


def test_perf_002_requires_periodicity_and_a_meaningful_interval_sample():
    source = snapshot(
        topics=[
            topic("/timer", jitter_cv=0.31, periodic=True),
            topic("/events", jitter_cv=0.75, periodic=False),
            topic("/threshold", jitter_cv=0.3, periodic=True),
            topic("/too_short", jitter_cv=5, periodic=True, msg_count=2),
        ]
    )
    [finding] = findings("PERF-002", source)
    assert finding.entities == ["/timer"]


def test_perf_004_flags_relative_or_absolute_bandwidth_and_excludes_paused_topics():
    source = snapshot(
        topics=[
            topic("/a", bw_bytes_s=40),
            topic("/b", bw_bytes_s=25),
            topic("/c", bw_bytes_s=25),
            topic("/d", bw_bytes_s=10),
            topic("/paused", bw_bytes_s=1000, monitor_mode="off"),
        ]
    )
    assert [finding.entities for finding in findings("PERF-004", source)] == [["/a"]]
    config = RuleConfig(bandwidth_share=0.6, max_topic_bandwidth_bytes_s=24)
    assert [finding.entities for finding in findings("PERF-004", source, config)] == [
        ["/a"],
        ["/b"],
        ["/c"],
    ]


def test_perf_008_requires_explicit_demotion_evidence_and_never_guesses_from_absent_stats():
    topics = [{"name": "/scan", "types": ["sensor_msgs/msg/LaserScan"]}]
    source = snapshot(topics=topics, monitoring={"demoted_topics": ["/scan", "/scan"]})
    [finding] = findings("PERF-008", source)
    assert finding.entities == ["/scan"]
    assert finding.severity == "info"
    assert finding.evidence[0].payload == {
        "topic": "/scan",
        "monitor_mode": "on_demand",
    }
    assert not findings("PERF-008", snapshot(topics=topics))
    assert not findings(
        "PERF-008", snapshot(topics=topics, monitoring={"cpu_percent": 90})
    )


@pytest.mark.parametrize(
    ("rule", "offered", "requested", "healthy_offered", "policy"),
    [
        (
            "QOS-002",
            {"durability": "volatile"},
            {"durability": "transient_local"},
            {"durability": "transient_local"},
            "durability",
        ),
        (
            "QOS-003",
            {"deadline_ms": 50},
            {"deadline_ms": 20},
            {"deadline_ms": 20},
            "deadline",
        ),
        ("QOS-003", {"deadline_infinite": True}, {"deadline_ms": 20}, {}, "deadline"),
        (
            "QOS-004",
            {"liveliness": "automatic"},
            {"liveliness": "manual_by_topic"},
            {"liveliness": "manual_by_topic"},
            "liveliness",
        ),
        (
            "QOS-004",
            {"liveliness": "manual_by_topic", "liveliness_lease_infinite": True},
            {"liveliness": "manual_by_topic", "liveliness_lease_ms": 10},
            {"liveliness": "manual_by_topic", "liveliness_lease_ms": 9},
            "liveliness_lease",
        ),
    ],
)
def test_qos_pair_rules_confirm_profiles_and_skip_unknown_or_compatible_pairs(
    rule, offered, requested, healthy_offered, policy
):
    subscriber = node("/consumer", endpoint("sub", "/consumer", "/data", **requested))
    mismatch = node("/driver", endpoint("pub", "/driver", "/data", **offered))
    healthy = node("/driver", endpoint("pub", "/driver", "/data", **healthy_offered))
    [finding] = findings(rule, snapshot(nodes=[subscriber, mismatch]))
    assert finding.entities == ["/data", "/consumer", "/driver"]
    assert finding.evidence[0].payload[0][policy] == "incompatible"
    assert findings(rule, snapshot(nodes=[subscriber, healthy])) == []


def test_qos_005_observed_high_bandwidth_requires_reliable_sensor_publishers():
    message_type = "sensor_msgs/msg/Image"
    measured = {
        "name": "/camera",
        "types": [message_type],
        "stats": stats("/camera", hz_avg=20, bw_bytes_s=2_000_000),
    }
    reliable = node(
        "/camera_driver",
        endpoint(
            "pub", "/camera_driver", "/camera", message_type, reliability="reliable"
        ),
    )
    efficient = node(
        "/camera_driver",
        endpoint(
            "pub", "/camera_driver", "/camera", message_type, reliability="best_effort"
        ),
    )
    [finding] = findings("QOS-005", snapshot(nodes=[reliable], topics=[measured]))
    assert finding.entities == ["/camera", "/camera_driver"]
    assert findings("QOS-005", snapshot(nodes=[efficient], topics=[measured])) == []


def test_qos_006_checks_only_configured_latched_topics_with_volatile_publisher():
    nodes = [
        node(
            "/map_server",
            endpoint("pub", "/map_server", "/field_map", durability="volatile"),
        )
    ]
    source = snapshot(nodes=nodes)
    assert findings("QOS-006", source) == []
    [finding] = findings(
        "QOS-006", source, RuleConfig(latched_topics=frozenset({"/field_map"}))
    )
    assert finding.entities == ["/field_map", "/map_server"]


def log(
    message: str, name: str = "/fixture", *, age_s: float = 0.25, level: str = "warning"
):
    return {
        "ts": NOW - timedelta(seconds=age_s),
        "node": name,
        "level": level,
        "message": message,
    }


def test_log_001_uses_reviewed_patterns_and_keeps_latest_matched_evidence():
    source = snapshot(
        logs=[
            log("driver: expected fixture failure", age_s=0.8),
            log("OK"),
            log("driver: expected fixture failure", age_s=0.2),
        ]
    )
    signature = LogSignature(
        "fixture-error",
        r"expected fixture failure",
        "The fixture rejected its test input.",
        "Use valid test input.",
        severity="error",
        distros=frozenset({"jazzy"}),
    )
    other_distro = LogSignature(
        "wrong-distro",
        r"fixture",
        "Other distribution.",
        "Inspect config.",
        distros=frozenset({"humble"}),
    )
    results = [
        finding
        for finding in evaluate_snapshot(
            source, log_signatures=(signature, other_distro)
        )
        if finding.rule_id == "LOG-001"
    ]
    [finding] = results
    assert finding.entities == ["/fixture"]
    assert finding.severity == "error"
    assert finding.evidence[0].payload["entry_id"] == "fixture-error"
    assert (
        finding.evidence[0].payload["ts"] == (NOW - timedelta(seconds=0.2)).isoformat()
    )
    assert findings("LOG-001", source) == []


def test_log_002_counts_observed_logs_and_repeats_within_configured_window():
    aggressive = RuleConfig(logs_per_s=4, repeated_logs_per_s=2)
    repeated = [log("repeat", name) for name in ("/a", "/a", "/b")]
    source = snapshot(
        logs=[*repeated, log("repeat", age_s=1), log("future", age_s=-0.5)]
    )
    [finding] = findings("LOG-002", source, aggressive)
    assert finding.entities == ["/a", "/b"]
    assert finding.evidence[0].payload["count"] == 3
    volume = snapshot(logs=[log(str(index), "/a") for index in range(51)])
    assert findings("LOG-002", volume)[0].entities == ["/a"]
    assert findings("LOG-002", snapshot(logs=repeated[:2]), aggressive) == []


def test_tf_006_checks_explicit_static_frame_expectations():
    source = snapshot(
        tf={"frames": [frame("mount", "chassis", observed_topics=["/tf"])]}
    )
    assert findings("TF-006", source) == []
    [finding] = findings(
        "TF-006", source, RuleConfig(static_frames=frozenset({"mount"}))
    )
    assert finding.entities == ["mount", "/tf"]
