"""Publish disposable M1 positive and negative scenarios on loopback only."""

import argparse
import socket
from array import array

import rclpy
from geometry_msgs.msg import PoseStamped, TransformStamped
from rclpy.executors import SingleThreadedExecutor
from rclpy.node import Node
from rclpy.parameter import Parameter
from rclpy.qos import DurabilityPolicy, LivelinessPolicy, QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import Image
from std_msgs.msg import Int32, String
from std_srvs.srv import Trigger
from tf2_msgs.msg import TFMessage

POSE_FRAME = "fixture_robot/base"


def require_isolation() -> None:
    if {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise SystemExit("Run the live rules fixture in a network-disabled container")


def ignore(_message: object) -> None:
    pass


def reply(_request: Trigger.Request, response: Trigger.Response) -> Trigger.Response:
    response.success = True
    return response


def add_graph_scenario(source: Node, sink: Node, fault: bool) -> None:
    source.create_publisher(String, "/fixture_unused", 10)
    if not fault:
        sink.create_subscription(String, "/fixture_unused", ignore, 10)
    source.create_publisher(String, "/fixture_graph_types", 10)
    if not fault:
        sink.create_subscription(String, "/fixture_graph_types", ignore, 10)
    source.create_publisher(String, "/fixture_signal", 10)
    sink.create_subscription(
        String, "/fixture_signl" if fault else "/fixture_signal", ignore, 10
    )
    source.create_publisher(String, "/fixture_cmd", 10)
    sink.create_subscription(String, "/fixture_cmd", ignore, 10)
    if fault:
        sink.create_publisher(String, "/fixture_cmd", 10)
    sink.create_client(Trigger, "/fixture_trigger")
    if not fault:
        source.create_service(Trigger, "/fixture_trigger", reply)


def add_qos_scenario(source: Node, sink: Node, fault: bool) -> None:
    from rclpy.duration import Duration

    reliable = ReliabilityPolicy.RELIABLE
    transient = DurabilityPolicy.TRANSIENT_LOCAL
    volatile = DurabilityPolicy.VOLATILE
    automatic = LivelinessPolicy.AUTOMATIC
    manual = LivelinessPolicy.MANUAL_BY_TOPIC
    cases = (
        (
            "/fixture_reliability",
            QoSProfile(
                depth=10,
                reliability=ReliabilityPolicy.BEST_EFFORT if fault else reliable,
            ),
            QoSProfile(depth=10, reliability=reliable),
        ),
        (
            "/fixture_durability",
            QoSProfile(depth=10, durability=volatile if fault else transient),
            QoSProfile(depth=10, durability=transient),
        ),
        (
            "/fixture_deadline",
            QoSProfile(depth=10, deadline=Duration(seconds=2 if fault else 0.25)),
            QoSProfile(depth=10, deadline=Duration(seconds=0.5)),
        ),
        (
            "/fixture_liveliness",
            QoSProfile(depth=10, liveliness=automatic if fault else manual),
            QoSProfile(depth=10, liveliness=manual),
        ),
        (
            "/map",
            QoSProfile(depth=1, durability=volatile if fault else transient),
            QoSProfile(depth=1),
        ),
    )
    for topic, offered, requested in cases:
        source.create_publisher(String, topic, offered)
        sink.create_subscription(String, topic, ignore, requested)

    camera = source.create_publisher(
        Image,
        "/fixture_camera",
        QoSProfile(
            depth=1, reliability=reliable if fault else ReliabilityPolicy.BEST_EFFORT
        ),
    )
    sink.create_subscription(
        Image,
        "/fixture_camera",
        ignore,
        QoSProfile(depth=1, reliability=ReliabilityPolicy.BEST_EFFORT),
    )
    frame = Image(height=128, width=1024, encoding="mono8", step=1024)
    frame.data = array("B", bytes(128 * 1024))
    source.create_timer(0.05, lambda: camera.publish(frame))


def add_clock_and_logs(source: Node, sink: Node, fault: bool) -> None:
    pose = source.create_publisher(PoseStamped, "/fixture_header", 10)
    transforms = source.create_publisher(TFMessage, "/tf", 10)
    sink.create_subscription(PoseStamped, "/fixture_header", ignore, 10)
    clock = source.get_clock()

    def publish_header() -> None:
        message = PoseStamped()
        stamp = clock.now().to_msg()
        message.header.frame_id = POSE_FRAME
        if not fault:
            message.header.stamp = stamp
        pose.publish(message)

        transform = TransformStamped()
        transform.header.stamp = stamp
        transform.header.frame_id = "map"
        transform.child_frame_id = "base" if fault else POSE_FRAME
        transform.transform.rotation.w = 1.0
        frames = [transform]
        for child in (
            "/fixture_laser" if fault else "fixture_laser",
            "fixture_arm",
            "fixture_Arm" if fault else "fixture_gripper",
        ):
            extra = TransformStamped()
            extra.header = transform.header
            extra.child_frame_id = child
            extra.transform.rotation.w = 1.0
            frames.append(extra)
        transforms.publish(TFMessage(transforms=frames))

    source.create_timer(0.05, publish_header)
    if fault:
        logger = source.get_logger()
        source.create_timer(0.025, lambda: logger.warning("fixture repeated message"))
        source.create_timer(
            0.5, lambda: logger.warning("fixture incompatible QoS policy RELIABILITY")
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", choices=("fault", "healthy"))
    parser.add_argument("--foreign-type-subscriber", action="store_true")
    args = parser.parse_args()
    fault = args.scenario == "fault"
    require_isolation()
    rclpy.init(args=[])
    if args.foreign_type_subscriber:
        node = Node("fixture_mismatched_consumer", enable_rosout=False)
        node.create_subscription(Int32, "/fixture_graph_types", ignore, 10)
        try:
            rclpy.spin(node)
        except (KeyboardInterrupt, rclpy.executors.ExternalShutdownException):
            pass
        finally:
            node.destroy_node()
            rclpy.try_shutdown()
        return
    source = Node("fixture_m1_source")
    sink = Node(
        "fixture_m1_sink", parameter_overrides=[Parameter("use_sim_time", value=fault)]
    )
    duplicate_a = Node(
        "fixture_duplicate", enable_rosout=False, start_parameter_services=False
    )
    duplicate_b = Node(
        "fixture_duplicate" if fault else "fixture_unique",
        enable_rosout=False,
        start_parameter_services=False,
    )
    # Discovery sees this node and its parameter services even when no executor services its requests.
    delayed = Node("fixture_unresponsive")
    executor = SingleThreadedExecutor()
    nodes = source, sink, duplicate_a, duplicate_b, delayed
    for node in nodes if not fault else nodes[:-1]:
        executor.add_node(node)
    add_graph_scenario(source, sink, fault)
    add_qos_scenario(source, sink, fault)
    add_clock_and_logs(source, sink, fault)
    try:
        executor.spin()
    except (KeyboardInterrupt, rclpy.executors.ExternalShutdownException):
        pass
    finally:
        executor.shutdown()
        for node in nodes:
            node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
