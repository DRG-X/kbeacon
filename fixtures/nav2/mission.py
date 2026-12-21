"""Send a short navigation mission through the installed Nav2 pose topics."""

import argparse
import json
import socket
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from hashlib import sha256
from math import dist, isfinite
from pathlib import Path

from payload_footprint import apply_payload_footprint
from velocity_mux import inspect_velocity_route

START_XY = (-2.0, -0.5)
GOAL_XY = (-1.35, -0.5)
STARTUP_LIMIT = 90
GOAL_LIMIT = 45
MIN_MOVEMENT_M = 0.30
_CLOCK_SKEW_NS = 200_000_000
_MAP_DIGESTS = {
    "tb3_sandbox.yaml": "2a284eba0a3aa4a904bce71734c56a543e979899f1cf34daad6e8215e608b438",
    "tb3_sandbox.pgm": "0103b9dfaa3b79592af71cc35d64f69cfbd3565d173160820ad8ef56cd27b3fc",
}
_STAGE_NODES = {
    "localization": ("map_server", "amcl"),
    "navigation": (
        "controller_server",
        "smoother_server",
        "planner_server",
        "route_server",
        "behavior_server",
        "velocity_smoother",
        "collision_monitor",
        "bt_navigator",
        "waypoint_follower",
        "docking_server",
    ),
}


def verify_mission_map(directory: Path) -> Path:
    for filename, expected in _MAP_DIGESTS.items():
        if sha256((directory / filename).read_bytes()).hexdigest() != expected:
            raise ValueError(f"{filename} differs from the reviewed Nav2 1.3.14 map")
    return directory / "tb3_sandbox.yaml"


@dataclass(frozen=True, slots=True)
class GoalObservation:
    uuid: bytes
    stamp_ns: int
    status: int


@dataclass(slots=True)
class MissionGoal:
    """Match the goal created by Nav2's topic callback in a private ROS domain."""

    previous_ids: set[bytes] = field(default_factory=set)
    not_before_ns: int | None = None
    observed: GoalObservation | None = None
    ambiguous: bool = False

    def arm(self, published_ns: int) -> None:
        self.not_before_ns = max(1, published_ns - _CLOCK_SKEW_NS)

    def receive(self, statuses: Iterable[GoalObservation]) -> None:
        for item in statuses:
            if self.not_before_ns is None:
                self.previous_ids.add(item.uuid)
            elif (
                item.uuid not in self.previous_ids
                and item.stamp_ns >= self.not_before_ns
            ):
                if self.observed is None or item.uuid == self.observed.uuid:
                    self.observed = item
                else:
                    self.ambiguous = True


def _stamp_ns(stamp) -> int:
    return stamp.sec * 1_000_000_000 + stamp.nanosec


def _position(message) -> tuple[float, float] | None:
    position = message.pose.pose.position
    xy = (position.x, position.y)
    return xy if all(map(isfinite, xy)) else None


def _set_pose(pose, xy: tuple[float, float]) -> None:
    pose.position.x, pose.position.y = xy
    pose.orientation.w = 1.0


def _wait_for(node, deadline: float, predicate, description: str) -> None:
    from rclpy import spin_once

    while not predicate():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError(f"Timed out waiting for {description}")
        spin_once(node, timeout_sec=min(0.2, remaining))


def _wait_active(node, name: str, deadline: float) -> None:
    from lifecycle_msgs.msg import State
    from lifecycle_msgs.srv import GetState
    from rclpy import spin_once, spin_until_future_complete

    client = node.create_client(GetState, f"/{name}/get_state")
    try:
        _wait_for(node, deadline, client.service_is_ready, f"{name} lifecycle service")
        while (remaining := deadline - time.monotonic()) > 0:
            future = client.call_async(GetState.Request())
            spin_until_future_complete(node, future, timeout_sec=min(1.0, remaining))
            if not future.done():
                future.cancel()
            elif future.result().current_state.id == State.PRIMARY_STATE_ACTIVE:
                return
            spin_once(node, timeout_sec=0.1)
        raise RuntimeError(f"Timed out waiting for active {name}")
    finally:
        node.destroy_client(client)


def _stage_service(stage: str) -> str:
    return f"/lifecycle_manager_{stage}/manage_nodes"


def _missing_stage_services(
    advertised: Iterable[tuple[str, list[str]]], stage: str
) -> list[str]:
    required = {_stage_service(stage): "nav2_msgs/srv/ManageLifecycleNodes"}
    for name in _STAGE_NODES[stage]:
        required[f"/{name}/get_state"] = "lifecycle_msgs/srv/GetState"
        required[f"/{name}/change_state"] = "lifecycle_msgs/srv/ChangeState"
    service_types = dict(advertised)
    return [
        f"{name} ({kind})"
        for name, kind in required.items()
        if kind not in service_types.get(name, ())
    ]


def _start_managed_nodes(node, stage: str, deadline: float) -> None:
    from nav2_msgs.srv import ManageLifecycleNodes
    from rclpy import spin_until_future_complete

    service = _stage_service(stage)
    client = node.create_client(ManageLifecycleNodes, service)
    missing: list[str] = []

    def ready():
        nonlocal missing
        missing = _missing_stage_services(node.get_service_names_and_types(), stage)
        return not missing and client.service_is_ready()

    try:
        try:
            _wait_for(node, deadline, ready, f"{stage} lifecycle discovery")
        except RuntimeError as exc:
            detail = ", ".join(missing) if missing else f"DDS match for {service}"
            raise RuntimeError(f"{exc}: {detail}") from exc
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError(f"No time remains to start {stage}")
        future = client.call_async(
            ManageLifecycleNodes.Request(command=ManageLifecycleNodes.Request.STARTUP)
        )
        spin_until_future_complete(node, future, timeout_sec=remaining)
        if not future.done():
            future.cancel()
            raise RuntimeError(f"Timed out waiting for {service} STARTUP")
        response = future.result()
        if response is None or not response.success:
            raise RuntimeError(f"{service} STARTUP reported failure")
        print(f"{service} STARTUP succeeded", flush=True)
    finally:
        node.destroy_client(client)


def _wait_for_map_to_odom(node, deadline: float) -> str:
    from rclpy.qos import qos_profile_sensor_data
    from tf2_msgs.msg import TFMessage

    stamp = 0

    def receive(message):
        nonlocal stamp
        for transform in message.transforms:
            if (
                transform.header.frame_id == "map"
                and transform.child_frame_id == "odom"
            ):
                stamp = max(stamp, _stamp_ns(transform.header.stamp))

    subscription = node.create_subscription(
        TFMessage, "/tf", receive, qos_profile_sensor_data
    )
    try:
        _wait_for(node, deadline, lambda: stamp > 0, "AMCL map-to-odom transform")
        return str(stamp)
    finally:
        node.destroy_subscription(subscription)


def _wait_for_velocity_route(node, deadline: float) -> None:
    from rclpy import spin_once

    readers = {
        "pub": node.get_publishers_info_by_topic,
        "sub": node.get_subscriptions_info_by_topic,
    }

    def endpoints(topic, kind):
        return (
            (f"{end.node_namespace.rstrip('/')}/{end.node_name}", end.topic_type)
            for end in readers[kind](topic)
        )

    while True:
        _, problems = inspect_velocity_route(endpoints)
        if not problems:
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError(
                "Velocity route failed before navigation: " + " | ".join(problems)
            )
        spin_once(node, timeout_sec=min(0.2, remaining))
        time.sleep(min(0.1, remaining))


def _run_mission(
    node,
    *,
    velocity_mux: bool = False,
    payload_footprint: bool = False,
    staged_bringup: bool = False,
) -> dict:
    from action_msgs.msg import GoalStatus, GoalStatusArray
    from geometry_msgs.msg import PoseStamped, PoseWithCovarianceStamped
    from nav_msgs.msg import Odometry
    from rclpy.qos import (
        DurabilityPolicy,
        QoSProfile,
        ReliabilityPolicy,
        qos_profile_action_status_default,
        qos_profile_sensor_data,
    )

    goal = MissionGoal()
    odom = None
    localization = None
    localized_stamp = 0

    def receive_odom(message):
        nonlocal odom
        odom = _position(message)

    def receive_localization(message):
        nonlocal localization, localized_stamp
        if message.header.frame_id == "map":
            localization = _position(message)
            localized_stamp = _stamp_ns(message.header.stamp)

    def receive_status(message):
        goal.receive(
            GoalObservation(
                bytes(status.goal_info.goal_id.uuid),
                _stamp_ns(status.goal_info.stamp),
                status.status,
            )
            for status in message.status_list
        )

    initial_pub = node.create_publisher(PoseWithCovarianceStamped, "/initialpose", 10)
    goal_pub = node.create_publisher(PoseStamped, "/goal_pose", 10)
    node.create_subscription(Odometry, "/odom", receive_odom, qos_profile_sensor_data)
    node.create_subscription(
        PoseWithCovarianceStamped,
        "/amcl_pose",
        receive_localization,
        QoSProfile(
            depth=1,
            durability=DurabilityPolicy.TRANSIENT_LOCAL,
            reliability=ReliabilityPolicy.RELIABLE,
        ),
    )
    status_sub = node.create_subscription(
        GoalStatusArray,
        "/navigate_to_pose/_action/status",
        receive_status,
        qos_profile_action_status_default,
    )

    startup = time.monotonic() + STARTUP_LIMIT
    if staged_bringup:
        _start_managed_nodes(node, "localization", startup)
    else:
        _wait_active(node, "amcl", startup)
    _wait_for(
        node,
        startup,
        lambda: (
            odom is not None
            and initial_pub.get_subscription_count()
            and node.get_clock().now().nanoseconds > 0
        ),
        "odometry, simulation time, and AMCL pose subscription",
    )
    initial_msg = PoseWithCovarianceStamped()
    initial_msg.header.frame_id = "map"
    initial_msg.header.stamp = node.get_clock().now().to_msg()
    initial_stamp = _stamp_ns(initial_msg.header.stamp)
    _set_pose(initial_msg.pose.pose, START_XY)
    for axis in (0, 7, 35):
        initial_msg.pose.covariance[axis] = 0.01
    initial_pub.publish(initial_msg)
    print("Published /initialpose at the configured simulation spawn", flush=True)
    _wait_for(
        node,
        startup,
        lambda: (
            localization is not None
            and localized_stamp >= initial_stamp - _CLOCK_SKEW_NS
            and dist(localization, START_XY) <= 0.25
        ),
        "AMCL localization at spawn",
    )
    localization_transform = None
    if staged_bringup:
        localization_transform = _wait_for_map_to_odom(node, startup)
        _start_managed_nodes(node, "navigation", startup)
    else:
        _wait_active(node, "bt_navigator", startup)
    _wait_for(
        node,
        startup,
        lambda: goal_pub.get_subscription_count() and status_sub.get_publisher_count(),
        "NavigateToPose goal and status endpoints",
    )
    footprint = apply_payload_footprint(node, startup) if payload_footprint else None
    if velocity_mux:
        _wait_for_velocity_route(node, startup)
        print(
            "Verified the multiplexed velocity route before sending the goal",
            flush=True,
        )
    initial_odom = odom
    if initial_odom is None:
        raise RuntimeError("Odometry disappeared before sending the navigation goal")

    destination = PoseStamped()
    destination.header.frame_id = "map"
    destination.header.stamp = node.get_clock().now().to_msg()
    goal.arm(_stamp_ns(destination.header.stamp))
    _set_pose(destination.pose, GOAL_XY)
    goal_pub.publish(destination)
    print(f"Published /goal_pose at {GOAL_XY} in map", flush=True)
    mission_end = time.monotonic() + GOAL_LIMIT
    terminal = {
        GoalStatus.STATUS_SUCCEEDED,
        GoalStatus.STATUS_ABORTED,
        GoalStatus.STATUS_CANCELED,
    }
    _wait_for(
        node,
        mission_end,
        lambda: (
            goal.ambiguous
            or (goal.observed is not None and goal.observed.status in terminal)
        ),
        "terminal NavigateToPose action status",
    )
    if goal.ambiguous or goal.observed is None:
        raise RuntimeError(
            "Could not identify a unique NavigateToPose action for /goal_pose"
        )
    if goal.observed.status != GoalStatus.STATUS_SUCCEEDED:
        raise RuntimeError(
            f"NavigateToPose returned action status {goal.observed.status}"
        )
    _wait_for(
        node,
        mission_end,
        lambda: (
            goal.ambiguous
            or (
                odom is not None
                and dist(odom, initial_odom) >= MIN_MOVEMENT_M
                and localization is not None
                and dist(localization, GOAL_XY) <= 0.45
            )
        ),
        "odometry motion and localization near the goal",
    )
    if goal.ambiguous or odom is None or localization is None:
        raise RuntimeError(
            "Could not corroborate movement for the unique navigation goal"
        )
    result = {
        "status": "succeeded",
        "action": "/navigate_to_pose",
        "goal_uuid": goal.observed.uuid.hex(),
        "goal_accepted_ns": str(goal.observed.stamp_ns),
        "initial_pose_xy": START_XY,
        "initial_pose_published_ns": str(initial_stamp),
        "goal_pose_xy": GOAL_XY,
        "goal_pose_published_ns": str(_stamp_ns(destination.header.stamp)),
        "last_amcl_pose_xy": localization,
        "last_amcl_pose_ns": str(localized_stamp),
        "odom_displacement_m": round(dist(odom, initial_odom), 3),
    }
    if footprint is not None:
        result["payload_footprint"] = footprint
    if localization_transform is not None:
        result["staged_bringup"] = {
            "localization_manager": _stage_service("localization"),
            "map_to_odom_ns": localization_transform,
            "navigation_manager": _stage_service("navigation"),
        }
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--velocity-mux", action="store_true")
    parser.add_argument("--payload-footprint", action="store_true")
    parser.add_argument("--staged-bringup", action="store_true")
    args = parser.parse_args()
    report = args.report
    if {name for _, name in socket.if_nameindex()} != {"lo"}:
        parser.error("Start the mission in the network-disabled simulation container")

    import rclpy
    from rclpy.executors import ExternalShutdownException
    from rclpy.parameter import Parameter

    rclpy.init(args=[])
    node = rclpy.create_node(
        "nav2_smoke_mission",
        parameter_overrides=[Parameter("use_sim_time", value=True)],
    )
    try:
        outcome = _run_mission(
            node,
            velocity_mux=args.velocity_mux,
            payload_footprint=args.payload_footprint,
            staged_bringup=args.staged_bringup,
        )
        draft = report.with_suffix(".tmp")
        draft.write_text(json.dumps(outcome), encoding="utf-8")
        draft.replace(report)
        print(json.dumps(outcome), flush=True)
        rclpy.spin(node)
    except (ExternalShutdownException, KeyboardInterrupt):
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
