"""Bounded, streaming checks for signals with known ROS message semantics."""

from collections.abc import Iterator
from dataclasses import dataclass
from math import dist, isfinite
from typing import Any

from pydantic import JsonValue

from lens_bags.reader import BagMessage

SECOND = 1_000_000_000
POSE_TYPES = {
    "geometry_msgs/msg/PoseStamped",
    "geometry_msgs/msg/PoseWithCovarianceStamped",
    "nav_msgs/msg/Odometry",
}
TF_TYPE = "tf2_msgs/msg/TFMessage"
CLOCK_TYPE = "rosgraph_msgs/msg/Clock"
_SIGNAL_TYPES = POSE_TYPES | {TF_TYPE, CLOCK_TYPE}
_TF_PEER_NAMES = {"tf": "tf_static", "tf_static": "tf"}
_MAX_TRACKED_SIGNALS = 4_096
_MAX_POSE_SPEED_M_S = 10.0
_COVARIANCE_GROWTH = 100.0
_MIN_COVARIANCE_AFTER_GROWTH = 1.0


@dataclass(frozen=True, slots=True)
class SignalAnomaly:
    rule_id: str
    topic: str
    first: int
    last: int
    explanation: str
    data: dict[str, JsonValue]


@dataclass(frozen=True, slots=True)
class _Pose:
    log_ns: int
    stamp_ns: int
    position: tuple[float, float, float]
    covariance: tuple[float, ...]


@dataclass(slots=True)
class _Transform:
    log_ns: int
    stamp_ns: int
    parent: str
    recent_period_ns: int = 0
    intervals: int = 0

    def stale_threshold_ns(self) -> int:
        return max(SECOND, 5 * self.recent_period_ns)


def _stamp_ns(stamp: Any) -> int | None:
    if not 0 <= stamp.nanosec < SECOND:
        return None
    return stamp.sec * SECOND + stamp.nanosec


class SignalChecks:
    """Keep only recent evidence for observed stream identities."""

    def __init__(self) -> None:
        self._poses: dict[tuple[str, str, str, str], _Pose] = {}
        self._transforms: dict[tuple[str, str], _Transform] = {}
        self._clocks: dict[str, tuple[int, int]] = {}

    @staticmethod
    def supports(record: BagMessage) -> bool:
        return record.channel.msgtype in _SIGNAL_TYPES

    def observe(self, record: BagMessage, message: Any) -> Iterator[SignalAnomaly]:
        typename = record.channel.msgtype
        if typename in POSE_TYPES:
            yield from self._observe_pose(record, message)
        elif typename == TF_TYPE:
            yield from self._observe_transforms(record, message)
        elif typename == CLOCK_TYPE:
            yield from self._observe_clock(record, message)

    def _observe_pose(
        self, record: BagMessage, message: Any
    ) -> Iterator[SignalAnomaly]:
        topic = record.channel.topic
        frame = message.header.frame_id
        if not frame or len(frame) > 256:
            return
        typename = record.channel.msgtype
        child = message.child_frame_id if typename == "nav_msgs/msg/Odometry" else ""
        if len(child) > 256:
            return
        key = (topic, typename, frame, child)
        previous = self._poses.get(key)
        if previous is None and len(self._poses) >= _MAX_TRACKED_SIGNALS:
            return
        has_covariance = typename != "geometry_msgs/msg/PoseStamped"
        pose = message.pose.pose if has_covariance else message.pose
        position = (pose.position.x, pose.position.y, pose.position.z)
        if not all(isfinite(value) for value in position):
            return
        covariance = (
            tuple(float(message.pose.covariance[index]) for index in range(0, 36, 7))
            if has_covariance
            else ()
        )
        stamp = _stamp_ns(message.header.stamp)
        if stamp is None:
            return
        current = _Pose(record.log_ns, stamp, position, covariance)
        if previous is not None and current.log_ns <= previous.log_ns:
            return
        self._poses[key] = current
        if previous is None:
            return
        both_stamped = current.stamp_ns != 0 and previous.stamp_ns != 0
        both_unstamped = current.stamp_ns == 0 and previous.stamp_ns == 0
        if not both_stamped and not both_unstamped:
            return
        elapsed_ns = (
            current.stamp_ns - previous.stamp_ns
            if both_stamped
            else current.log_ns - previous.log_ns
        )
        if elapsed_ns <= 0:
            return
        speed = dist(previous.position, current.position) / (elapsed_ns / SECOND)
        if isfinite(speed) and speed > _MAX_POSE_SPEED_M_S:
            yield SignalAnomaly(
                "BAG-005",
                topic,
                previous.log_ns,
                current.log_ns,
                f"{topic} exceeded the default pose speed limit in frame {frame}.",
                {
                    "condition": "pose_speed",
                    "frame": frame,
                    "speed_m_s": speed,
                    "limit_m_s": _MAX_POSE_SPEED_M_S,
                    "elapsed_ns": elapsed_ns,
                    "time_basis": "header" if both_stamped else "log",
                },
            )
        for axis, (before, after) in enumerate(zip(previous.covariance, covariance)):
            if (
                isfinite(before)
                and isfinite(after)
                and before > 0
                and after >= _MIN_COVARIANCE_AFTER_GROWTH
                and after >= before * _COVARIANCE_GROWTH
            ):
                yield SignalAnomaly(
                    "BAG-005",
                    topic,
                    previous.log_ns,
                    current.log_ns,
                    f"{topic} covariance grew abruptly on diagonal entry {axis}.",
                    {
                        "condition": "covariance_growth",
                        "frame": frame,
                        "diagonal_index": axis,
                        "previous_variance": before,
                        "current_variance": after,
                        "growth_threshold": _COVARIANCE_GROWTH,
                    },
                )
                break

    def _observe_transforms(
        self, record: BagMessage, message: Any
    ) -> Iterator[SignalAnomaly]:
        topic = record.channel.topic
        namespace, separator, name = topic.rpartition("/")
        dynamic = name != "tf_static"
        peer_name = _TF_PEER_NAMES.get(name)
        peer_topic = f"{namespace}{separator}{peer_name}" if peer_name else None
        for transform in message.transforms:
            parent = transform.header.frame_id
            child = transform.child_frame_id
            stamp = _stamp_ns(transform.header.stamp)
            if (
                not child
                or not parent
                or max(len(child), len(parent)) > 256
                or stamp is None
            ):
                continue
            key = (topic, child)
            previous = self._transforms.get(key)
            if previous is not None and record.log_ns < previous.log_ns:
                continue
            if (
                peer_topic is not None
                and (peer := self._transforms.get((peer_topic, child))) is not None
                and peer.parent != parent
                # Earlier static assignments are persistent. Earlier dynamic ones
                # alone cannot corroborate a conflict when a static link is added.
                and (
                    peer.log_ns == record.log_ns
                    or (dynamic and peer.log_ns < record.log_ns)
                )
            ):
                yield SignalAnomaly(
                    "BAG-006",
                    topic if dynamic else peer_topic,
                    min(peer.log_ns, record.log_ns),
                    max(peer.log_ns, record.log_ns),
                    f"The recorded static and dynamic TF topics assigned different parents to {child}.",
                    {
                        "condition": "tf_cross_topic_parent_conflict",
                        "child": child,
                        "static_topic": peer_topic if dynamic else topic,
                        "static_parent": peer.parent if dynamic else parent,
                        "dynamic_parent": parent if dynamic else peer.parent,
                    },
                )
            if previous is None:
                if len(self._transforms) < _MAX_TRACKED_SIGNALS:
                    self._transforms[key] = _Transform(record.log_ns, stamp, parent)
                continue
            elapsed = record.log_ns - previous.log_ns
            if parent != previous.parent:
                yield SignalAnomaly(
                    "BAG-006",
                    topic,
                    previous.log_ns,
                    record.log_ns,
                    f"The recorded transform parent for {child} changed.",
                    {
                        "condition": "tf_parent_change",
                        "child": child,
                        "previous_parent": previous.parent,
                        "current_parent": parent,
                    },
                )
            elif (
                dynamic
                and stamp > 0
                and previous.stamp_ns > 0
                and stamp < previous.stamp_ns
            ):
                yield SignalAnomaly(
                    "BAG-006",
                    topic,
                    previous.log_ns,
                    record.log_ns,
                    f"The dynamic transform stamp for {child} moved backwards.",
                    {
                        "condition": "tf_stamp_reversal",
                        "child": child,
                        "previous_stamp_ns": previous.stamp_ns,
                        "current_stamp_ns": stamp,
                    },
                )
            if (
                dynamic
                and previous.intervals >= 2
                and elapsed > previous.stale_threshold_ns()
            ):
                yield self._stale(topic, child, previous, record.log_ns)
            elif elapsed > 0:
                previous.recent_period_ns = (
                    (3 * previous.recent_period_ns + elapsed) // 4
                    if previous.intervals
                    else elapsed
                )
                previous.intervals = min(2, previous.intervals + 1)
            previous.log_ns = record.log_ns
            previous.stamp_ns = stamp
            previous.parent = parent

    @staticmethod
    def _stale(
        topic: str, child: str, previous: _Transform, last: int
    ) -> SignalAnomaly:
        return SignalAnomaly(
            "BAG-006",
            topic,
            previous.log_ns,
            last,
            f"Dynamic transform updates for {child} became stale in the recording.",
            {
                "condition": "tf_stale",
                "child": child,
                "gap_ns": last - previous.log_ns,
                "threshold_ns": previous.stale_threshold_ns(),
            },
        )

    def _observe_clock(
        self, record: BagMessage, message: Any
    ) -> Iterator[SignalAnomaly]:
        topic = record.channel.topic
        stamp = _stamp_ns(message.clock)
        if stamp is None:
            return
        previous = self._clocks.get(topic)
        if previous is None and len(self._clocks) >= _MAX_TRACKED_SIGNALS:
            return
        self._clocks[topic] = (record.log_ns, stamp)
        if previous is None:
            return
        log_delta = record.log_ns - previous[0]
        clock_delta = stamp - previous[1]
        if clock_delta < 0 or (log_delta > 0 and clock_delta - log_delta > SECOND):
            yield SignalAnomaly(
                "BAG-007",
                topic,
                min(previous[0], record.log_ns),
                max(previous[0], record.log_ns),
                f"The recorded clock {'reversed' if clock_delta < 0 else 'jumped forwards'}.",
                {
                    "condition": "clock_jump",
                    "clock_delta_ns": clock_delta,
                    "log_delta_ns": log_delta,
                    "forward_excess_threshold_ns": SECOND,
                },
            )

    def finish(self, end_ns: int) -> Iterator[SignalAnomaly]:
        for (topic, child), previous in self._transforms.items():
            if (
                topic.rsplit("/", 1)[-1] != "tf_static"
                and previous.intervals >= 2
                and end_ns - previous.log_ns > previous.stale_threshold_ns()
            ):
                yield self._stale(topic, child, previous, end_ns)
