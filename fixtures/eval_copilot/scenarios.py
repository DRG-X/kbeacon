"""Synthetic observations for mixed-fault local Copilot evaluation."""

from datetime import datetime, timedelta, timezone

from lens_core.models import Snapshot
from lens_core.rules.context import LogSignature, RuleConfig

STAMP = datetime(2026, 11, 30, 10, tzinfo=timezone.utc)
OLD = STAMP - timedelta(seconds=45)
TEXT = "std_msgs/msg/String"


def node(name, *endpoints, **data):
    namespace, _, base = name.rpartition("/")
    return {
        "fqn": name,
        "name": base,
        "namespace": namespace or "/",
        "endpoints": [
            {
                "gid": f"{name}:{kind}:{topic}:{index}",
                "node_fqn": name,
                "kind": kind,
                "topic": topic,
                "type": message_type,
                "qos": qos,
            }
            for index, (kind, topic, message_type, qos) in enumerate(endpoints)
        ],
        **data,
    }


def pub(topic, message_type=TEXT, **qos):
    return "pub", topic, message_type, qos


def sub(topic, message_type=TEXT, **qos):
    return "sub", topic, message_type, qos


def topic(name, message_type=TEXT, **measurements):
    return {
        "name": name,
        "types": [message_type],
        "stats": {
            "topic": name,
            "hz_avg": 10,
            "hz_min": None,
            "hz_max": None,
            "jitter_cv": None,
            "last_msg_age_ms": None,
            "window_s": 10,
            "bw_bytes_s": 25,
            "msg_count": 100,
            "monitor_mode": "rate_only",
            **measurements,
        },
    }


def frame(name, parent, **data):
    return {"id": name, "parent": parent, "is_static": False, **data}


def log(name, message):
    return {
        "ts": STAMP - timedelta(milliseconds=500),
        "node": name,
        "level": "warning",
        "message": message,
    }


def interface(name, type_name="example_interfaces/srv/Trigger"):
    return {"name": name, "types": [type_name]}


SCENARIOS = {
    "delivery": {
        "nodes": [
            node("/map_source", pub("/map", durability="volatile")),
            node("/map_consumer", sub("/map", durability="transient_local")),
            node("/deadline_driver", pub("/pressure", deadline_ms=50)),
            node("/deadline_consumer", sub("/pressure", deadline_ms=20)),
            node("/presence_driver", pub("/presence", liveliness="automatic")),
            node("/presence_consumer", sub("/presence", liveliness="manual_by_topic")),
            node(
                "/camera_driver",
                pub(
                    "/inspection_image", "sensor_msgs/msg/Image", reliability="reliable"
                ),
            ),
            node(
                "/updates_driver",
                pub(
                    "/status_updates",
                    reliability="reliable",
                    history="keep_last",
                    depth=8,
                ),
            ),
            node(
                "/updates_aux",
                pub(
                    "/status_updates",
                    reliability="best_effort",
                    history="keep_last",
                    depth=4,
                ),
            ),
        ],
        "topics": [
            topic(
                "/inspection_image",
                "sensor_msgs/msg/Image",
                hz_avg=20,
                bw_bytes_s=2_000_000,
            )
        ],
    },
    "routes": {
        "nodes": [
            node(
                "/device",
                pub("/robot/laser_scan"),
                pub("/type_conflict"),
                pub("/unused_debug"),
            ),
            node(
                "/monitor",
                sub("/laser_scan"),
                sub("/type_conflict", "std_msgs/msg/Int32"),
            ),
            node("/arm/node"),
            node("/arm/node"),
            node("/teleop", pub("/cmd_vel")),
            node("/controller", pub("/cmd_vel")),
            node("/base", sub("/cmd_vel")),
        ],
        "observations": {
            "unpublished_since": {"/laser_scan": OLD},
            "unsubscribed_since": {"/unused_debug": OLD},
        },
    },
    "interfaces": {
        "nodes": [
            node(
                "/inspection_client",
                clients=[
                    {
                        "name": "/inspect_part",
                        "types": ["example_interfaces/srv/Trigger"],
                    }
                ],
            ),
            node(
                "/navigation_client",
                action_clients=[
                    {"name": "/route_to", "types": ["nav2_msgs/action/NavigateToPose"]}
                ],
            ),
            node("/param_source"),
            node("/param_transient"),
        ],
        "observations": {
            "unserved_since": {"/inspect_part": OLD},
            "parameter_service_timeouts": {"/param_source": 4, "/param_transient": 2},
        },
    },
    "simulation": {
        "nodes": [node("/simulation_node"), node("/wallclock_node")],
        "clock": {
            "sim_time_nodes": ["/simulation_node"],
            "system_time_nodes": ["/wallclock_node"],
            "clock_present": False,
        },
        "topics": [
            topic(
                "/odometry_time",
                header_samples=[{"stamp_ns": 8_000_000_000, "clock_ns": 5_000_000_000}],
            )
        ],
        "tf": {
            "frames": [
                frame("outdated_link", "sim_origin", age_ms=6000, rate_hz=20),
                frame("future_link", "sim_origin", age_ms=-250, rate_hz=10),
            ]
        },
    },
    "transforms": {
        "tf": {
            "frames": [
                frame("left_link", "left_origin"),
                frame("right_link", "right_origin"),
                frame("loop_a", "loop_b"),
                frame("loop_b", "loop_a"),
                frame("branch_link", "left_origin", conflicts=["right_origin"]),
                frame(
                    "mount_link", "left_origin", observed_topics=["/tf"], is_static=True
                ),
            ]
        },
        "topics": [
            topic(
                "/lidar_data",
                header_samples=[{"frame_id": "stray_sensor", "stamp_ns": 100}],
            )
        ],
    },
    "throughput": {
        "topics": [
            topic("/cycle_status", hz_avg=6, msg_count=60),
            topic("/wheel_timer", jitter_cv=0.45, periodic=True),
            topic("/depth_bandwidth", bw_bytes_s=9000),
            topic("/event_burst", jitter_cv=0.8, periodic=False),
            topic("/disabled_stream", bw_bytes_s=100_000, monitor_mode="off"),
        ],
    },
    "logs": {
        "nodes": [node("/log_source"), node("/calibration"), node("/nominal_log")],
        "logs": [
            *(log("/log_source", "Synthetic scheduler warning") for _ in range(24)),
            log("/calibration", "Synthetic calibration table rejected"),
            log("/nominal_log", "Synthetic diagnostic cycle complete"),
        ],
    },
    "delivery_boundaries": {
        "nodes": [
            node("/drive_tx", pub("/drive_samples", reliability="best_effort")),
            node("/drive_rx", sub("/drive_samples", reliability="reliable")),
            node("/safety_tx", pub("/safety_ping", deadline_infinite=True)),
            node("/safety_rx", sub("/safety_ping", deadline_ms=25)),
            node(
                "/payload_tx",
                pub(
                    "/payload_heartbeat",
                    liveliness="manual_by_topic",
                    liveliness_lease_ms=1500,
                ),
            ),
            node(
                "/payload_rx",
                sub(
                    "/payload_heartbeat",
                    liveliness="manual_by_topic",
                    liveliness_lease_ms=250,
                ),
            ),
            node(
                "/compatible_tx",
                pub("/compatible_samples", reliability="reliable"),
                pub("/fixture_cache", durability="transient_local"),
                pub("/ambient_probe"),
            ),
            node(
                "/compatible_rx",
                sub("/compatible_samples", reliability="best_effort"),
                sub("/fixture_cache", durability="volatile"),
                sub("/ambient_probe", deadline_ms=25),
            ),
        ],
    },
    "discovery_boundaries": {
        "nodes": [
            node("/pallet_picker", sub("/pick_result"), sub("/new_sensor")),
            node("/system_logging", pub("/rosout")),
            node("/manual_control", pub("/cmd_vel")),
            node("/auto_control", pub("/cmd_vel")),
            node("/vehicle/twist_mux", sub("/cmd_vel")),
            node("/line_a/tool", clients=[interface("/reset_tool")]),
            node(
                "/line_b/tool",
                clients=[interface("/get_fixture")],
                services=[interface("/get_fixture")],
            ),
            node("/calibration_tracker"),
        ],
        "observations": {
            "unpublished_since": {
                "/pick_result": OLD,
                "/new_sensor": STAMP - timedelta(seconds=2),
            },
            "unsubscribed_since": {"/rosout": OLD},
            "unserved_since": {"/reset_tool": OLD, "/get_fixture": OLD},
            "parameter_service_timeouts": {
                "/calibration_tracker": 3,
                "/removed_tracker": 7,
            },
        },
    },
    "action_interfaces": {
        "nodes": [
            node(
                "/bin_client",
                sub("/inspect_bin/_action/status", "action_msgs/msg/GoalStatusArray"),
                action_clients=[
                    interface("/inspect_bin", "example_interfaces/action/Fibonacci"),
                    interface("/resume_path", "nav2_msgs/action/NavigateToPose"),
                ],
            ),
            node(
                "/route_server",
                pub("/resume_path/_action/status", "action_msgs/msg/GoalStatusArray"),
                action_servers=[
                    interface("/inspect_bin", "nav2_msgs/action/NavigateToPose"),
                    interface("/resume_path", "nav2_msgs/action/NavigateToPose"),
                ],
            ),
        ],
    },
    "clock_boundaries": {
        "nodes": [
            node("/clock_source", pub("/clock", "rosgraph_msgs/msg/Clock")),
            node("/scanner_time"),
            node("/ambiguous_clock"),
        ],
        "clock": {
            "clock_present": True,
            "clock_publisher": "/clock_source",
            "sim_time_nodes": ["/scanner_time", "/ambiguous_clock"],
            "system_time_nodes": ["/ambiguous_clock"],
        },
        "topics": [
            topic("/camera_stamped", header_samples=[{"stamp_ns": 0}]),
            topic("/uncalibrated_clock", header_samples=[{"stamp_ns": 30_000_000_000}]),
            topic(
                "/clock_limit",
                header_samples=[
                    {"stamp_ns": 11_000_000_000, "clock_ns": 10_000_000_000}
                ],
            ),
            topic(
                "/micro_clock_offset",
                header_samples=[
                    {
                        "stamp_ns": 1_796_035_200_123_456_789,
                        "clock_ns": 1_796_035_199_123_456_782,
                    }
                ],
            ),
        ],
    },
    "transform_boundaries": {
        "tf": {
            "frames": [
                frame("isolated_loop", "isolated_loop"),
                frame("weld_fixture", "plant", observed_topics=["/tf"]),
                frame("linear_rail", "plant", observed_topics=["/tf_static"]),
                frame("slow_turntable", "plant", age_ms=1200, rate_hz=1),
                frame("delayed_belt", "plant", age_ms=6500, rate_hz=1),
                frame("border_frame", "plant", age_ms=-100),
                frame("camera_holder", "tool_stand"),
                frame("steady_brace", "plant", conflicts=["plant", "plant"]),
            ]
        },
        "topics": [
            topic(
                "/tool_camera",
                header_samples=[{"frame_id": "tool_stand", "stamp_ns": 100}],
            ),
        ],
    },
    "measurement_boundaries": {
        "topics": [
            topic("/learned_rate", hz_avg=5, bw_bytes_s=0),
            topic("/configured_rate", hz_avg=4, bw_bytes_s=0),
            topic("/required_pulse", jitter_cv=0.41, bw_bytes_s=0),
            topic("/sparse_pulse", jitter_cv=0.99, msg_count=2, bw_bytes_s=0),
            topic("/jitter_limit", jitter_cv=0.30, periodic=True, bw_bytes_s=0),
            topic("/peak_stream", bw_bytes_s=120_000, window_s=60),
            topic("/windowed_stream", bw_bytes_s=8000, window_s=5),
        ],
    },
    "aggregate_logs": {
        "nodes": [node("/dense_status"), node("/dense_control"), node("/old_report")],
        "logs": [
            *(log("/dense_status", f"Synthetic status {line}") for line in range(30)),
            *(log("/dense_control", f"Synthetic control {line}") for line in range(21)),
            {
                **log("/old_report", "Synthetic calibration table rejected"),
                "ts": OLD,
            },
        ],
    },
    "log_boundaries": {
        "ros_distro": "lyrical",
        "nodes": [
            node("/steady_report"),
            node("/other_distro"),
            node("/future_report"),
        ],
        "logs": [
            *(log("/steady_report", "Synthetic status pulse") for _ in range(20)),
            log("/other_distro", "Synthetic calibration table rejected"),
            {
                **log("/future_report", "Synthetic fixture zero reference missing"),
                "ts": STAMP + timedelta(seconds=1),
            },
        ],
    },
}

RULE_SETTINGS = {
    "transforms": RuleConfig(root_frames=frozenset({"left_link", "right_link"})),
    "throughput": RuleConfig(expected_rates={"/cycle_status": 10}),
    "transform_boundaries": RuleConfig(static_frames=frozenset({"weld_fixture"})),
    "measurement_boundaries": RuleConfig(
        expected_rates={"/configured_rate": 4},
        learned_rates={"/learned_rate": 25, "/configured_rate": 20},
        periodic_topics=frozenset({"/required_pulse", "/sparse_pulse"}),
        max_topic_bandwidth_bytes_s=100_000,
    ),
}
LOG_SIGNATURES = (
    LogSignature(
        "calibration-rejected-fixture",
        r"Synthetic calibration table rejected",
        "The local calibration component rejected its fixture table.",
        "Review the recorded calibration input.",
        severity="warning",
        distros=frozenset({"jazzy"}),
    ),
    LogSignature(
        "zero-reference-fixture",
        r"Synthetic fixture zero reference missing",
        "The fixture was started without a zero reference.",
        "Inspect the recorded boot configuration.",
    ),
)


def load_scenarios() -> dict[str, Snapshot]:
    return {
        name: Snapshot.model_validate(
            {
                "source_id": f"eval-{name}",
                "ts": STAMP,
                "ros_distro": "jazzy",
                "rmw": "rmw_cyclonedds_cpp",
                "domain_id": 23,
                **observations,
            }
        )
        for name, observations in SCENARIOS.items()
    }
