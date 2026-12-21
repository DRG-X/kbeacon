from lens_core.models import QoS
from lens_core.qos_advice import QosRole, recommend_qos

PROFILES: dict[QosRole, QoS] = {
    "latched": QoS(reliability="reliable", durability="transient_local", depth=1),
    "large_camera": QoS(reliability="best_effort", depth=2),
    "sensor_data": QoS(reliability="best_effort", depth=5),
    "command": QoS(reliability="reliable", depth=10),
    "state": QoS(reliability="reliable", depth=10),
}


def test_qos_advice_prioritizes_explicit_roles_and_uses_exact_evidence():
    latched = recommend_qos("/lab/tf_static", ["tf2_msgs/msg/TFMessage"], PROFILES)
    assert latched is not None and latched.profile.durability == "transient_local"
    camera = recommend_qos("/lab/stream", ["sensor_msgs/msg/Image"], PROFILES)
    assert camera is not None and camera.role == "large_camera"
    scan = recommend_qos("/lidar", ["sensor_msgs/msg/LaserScan"], PROFILES)
    assert scan is not None and scan.profile.reliability == "best_effort"
    command = recommend_qos("/lab/cmd_vel", ["geometry_msgs/msg/Twist"], PROFILES)
    assert command is not None and command.profile.reliability == "reliable"
    selected = recommend_qos(
        "/lab/stream", ["sensor_msgs/msg/Image"], PROFILES, role="state"
    )
    assert selected is not None and selected.role == "state" and selected.manual
    assert selected.reason == "Selected topic role"


def test_qos_advice_leaves_unknown_or_conflicting_topics_unclassified():
    assert recommend_qos("/anything", ["custom_msgs/msg/Payload"], PROFILES) is None
    assert (
        recommend_qos(
            "/camera", ["sensor_msgs/msg/Image", "std_msgs/msg/UInt32"], PROFILES
        )
        is None
    )
