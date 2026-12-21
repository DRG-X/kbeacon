"""Publish synthetic TF topology, timings and rates inside the isolated fixture."""

import argparse
from itertools import count

import rclpy
from geometry_msgs.msg import TransformStamped
from live_rules import ignore, require_isolation
from rclpy.duration import Duration
from rclpy.executors import ExternalShutdownException, SingleThreadedExecutor
from rclpy.node import Node
from rclpy.qos import QoSProfile
from std_msgs.msg import String
from tf2_msgs.msg import TFMessage


def add_transforms(source: Node, fault: bool) -> None:
    dynamic = source.create_publisher(TFMessage, "/tf", 10)
    static = source.create_publisher(
        TFMessage,
        "/tf_static",
        QoSProfile(depth=10, durability=rclpy.qos.DurabilityPolicy.TRANSIENT_LOCAL),
    )
    clock = source.get_clock()
    sequence = count()

    def transform(parent, child, stamp, position=0.0) -> TransformStamped:
        result = TransformStamped()
        result.header.stamp = stamp.to_msg()
        result.header.frame_id = parent
        result.child_frame_id = child
        result.transform.translation.x = position
        result.transform.rotation.w = 1.0
        return result

    def publish() -> None:
        index = next(sequence)
        now = clock.now()
        moving = [
            transform("map", "fixture_map_child", now),
            transform("odom", "fixture_odom_child", now),
        ]
        fixed = [transform("map", "fixture_calibration", now)]
        if fault:
            moving += [
                transform(
                    "map" if index % 2 else "fixture_map_child", "fixture_conflict", now
                ),
                transform("map", "fixture_future", now + Duration(seconds=1)),
                transform("fixture_cycle_b", "fixture_cycle_a", now),
                transform("fixture_cycle_a", "fixture_cycle_b", now),
                *fixed,
            ]
            fixed = [transform("map", "fixture_moving_static", now, float(index))]
        else:
            moving += [
                transform("map", "odom", now),
                transform("map", "fixture_conflict", now),
                transform("map", "fixture_future", now),
                transform("map", "fixture_cycle_a", now),
                transform("fixture_cycle_a", "fixture_cycle_b", now),
            ]
        dynamic.publish(TFMessage(transforms=moving))
        static.publish(TFMessage(transforms=fixed))

    source.create_timer(0.05, publish)


def add_rates(source: Node, sink: Node, fault: bool) -> None:
    def stream(topic: str):
        publisher = source.create_publisher(String, topic, 10)
        sink.create_subscription(String, topic, ignore, 10)
        return publisher

    rate = stream("/fixture_rate")
    jitter = stream("/fixture_jitter")
    bandwidth = stream("/fixture_bandwidth")
    fillers = [stream(f"/fixture_load_{i}") for i in range(4)]
    standard = String(data="x" * 4096)
    dominant = String(data="x" * (64 * 1024)) if fault else standard
    sequence = count()

    def publish_jitter() -> None:
        if next(sequence) % 10 in {0, 1, 2, 3, 8}:
            jitter.publish(standard)

    def publish_load() -> None:
        bandwidth.publish(dominant)
        for publisher in fillers:
            publisher.publish(standard)

    source.create_timer(0.2 if fault else 0.05, lambda: rate.publish(standard))
    source.create_timer(0.02, publish_jitter) if fault else source.create_timer(
        0.05, lambda: jitter.publish(standard)
    )
    source.create_timer(0.05, publish_load)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", choices=("fault", "healthy"))
    fault = parser.parse_args().scenario == "fault"
    require_isolation()
    rclpy.init(args=[])
    source = Node("fixture_m1_source")
    sink = Node("fixture_m1_sink")
    add_transforms(source, fault)
    add_rates(source, sink, fault)
    executor = SingleThreadedExecutor()
    executor.add_node(source)
    executor.add_node(sink)
    try:
        executor.spin()
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        executor.shutdown()
        sink.destroy_node()
        source.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
