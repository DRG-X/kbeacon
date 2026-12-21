"""Recommend role-specific QoS defaults from observed topic identity."""

from collections.abc import Mapping, Sequence
from typing import Literal

from pydantic import Field

from lens_core.models import Contract, QoS

QosRole = Literal["sensor_data", "command", "state", "latched", "large_camera"]

_LATCHED = {"tf_static", "map", "robot_description"}
_COMMAND = {"cmd_vel", "cmd_vel_stamped", "joint_command", "joint_commands"}
_STATE = {"joint_states", "odom", "odometry", "state", "status"}
_CAMERAS = {"sensor_msgs/msg/Image", "sensor_msgs/msg/CompressedImage"}
_SENSORS = {
    "sensor_msgs/msg/Imu",
    "sensor_msgs/msg/LaserScan",
    "sensor_msgs/msg/MagneticField",
    "sensor_msgs/msg/NavSatFix",
    "sensor_msgs/msg/PointCloud2",
    "sensor_msgs/msg/Range",
}


class QosAdvice(Contract):
    role: QosRole
    profile: QoS
    reason: str
    rationale: str
    confidence: float | None = Field(default=None, ge=0, le=1)
    manual: bool = False


_RATIONALE: dict[QosRole, str] = {
    "sensor_data": "Prefer fresh readings and bound queueing when samples arrive continuously.",
    "command": "Use reliable delivery for commands and avoid replaying old commands to late joiners.",
    "state": "Use reliable delivery with a bounded queue for state updates.",
    "latched": "Retain the newest value so late-joining subscribers can receive it.",
    "large_camera": "Favor recent frames and bound the memory used by queued images.",
}


def recommend_qos(
    topic: str,
    types: Sequence[str],
    profiles: Mapping[QosRole, QoS],
    *,
    role: QosRole | None = None,
) -> QosAdvice | None:
    if role is not None:
        return QosAdvice(
            role=role,
            profile=profiles[role].model_copy(),
            rationale=_RATIONALE[role],
            reason="Selected topic role",
            manual=True,
        )
    observed = set(types)
    if len(observed) != 1:
        return None
    message_type = next(iter(observed))
    leaf = topic.rsplit("/", 1)[-1]
    if leaf in _LATCHED:
        role, reason, confidence = "latched", f"Conventional topic name {leaf}", 0.9
    elif leaf in _COMMAND:
        role, reason, confidence = "command", f"Conventional topic name {leaf}", 0.9
    elif message_type in _CAMERAS:
        role, reason, confidence = "large_camera", f"Image type {message_type}", 0.9
    elif message_type in _SENSORS:
        role, reason, confidence = "sensor_data", f"Sensor type {message_type}", 0.85
    elif leaf in _STATE:
        role, reason, confidence = "state", f"Conventional topic name {leaf}", 0.75
    else:
        return None
    return QosAdvice(
        role=role,
        profile=profiles[role].model_copy(),
        reason=reason,
        rationale=_RATIONALE[role],
        confidence=confidence,
    )
