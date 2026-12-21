"""Capture ROS graph observations and bag messages on one UTC clock."""

import argparse
import base64
import json
import socket
import threading
import time

import rclpy
from geometry_msgs.msg import TransformStamped
from lens_agent.live import LiveObserver
from rclpy.context import Context
from rclpy.executors import SingleThreadedExecutor
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy
from std_msgs.msg import String
from tf2_msgs.msg import TFMessage

TOPIC = "/replay_paired"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", choices=["healthy", "fault"])
    scenario = parser.parse_args().scenario
    if {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise SystemExit("Use a network-disabled fixture container")
    fault = scenario == "fault"
    stop = threading.Event()
    ready = threading.Event()
    output = threading.Lock()

    def emit(event: dict) -> None:
        with output:
            print(json.dumps(event), flush=True)

    def record(topic: str, data: bytes) -> None:
        emit(
            {
                "topic": topic,
                "timestamp_ns": time.time_ns(),
                "data": base64.b64encode(data).decode(),
            }
        )

    def run_nodes() -> None:
        context = Context()
        rclpy.init(args=[], context=context)
        publisher = Node("paired_source", context=context)
        subscriber = Node("paired_consumer", context=context)
        recorder = Node("paired_recorder", context=context)
        executor = SingleThreadedExecutor(context=context)
        nodes = (publisher, subscriber, recorder)
        for node in nodes:
            executor.add_node(node)
        try:
            best_effort = QoSProfile(
                depth=10, reliability=ReliabilityPolicy.BEST_EFFORT
            )
            text = publisher.create_publisher(
                String, TOPIC, best_effort if fault else 10
            )
            transforms = publisher.create_publisher(TFMessage, "/tf", 10)
            subscriber.create_subscription(String, TOPIC, lambda _value: None, 10)
            recorder.create_subscription(
                String, TOPIC, lambda value: record(TOPIC, value), best_effort, raw=True
            )
            recorder.create_subscription(
                TFMessage,
                "/tf",
                lambda value: record("/tf", value),
                best_effort,
                raw=True,
            )
            count = 0

            def publish() -> None:
                nonlocal count
                count += 1
                text.publish(String(data="recorded fixture message"))
                transform = TransformStamped()
                transform.header.stamp = publisher.get_clock().now().to_msg()
                transform.header.frame_id = (
                    "map" if not fault or count % 2 else "other_parent"
                )
                transform.child_frame_id = "paired_child"
                transform.transform.rotation.w = 1.0
                transforms.publish(TFMessage(transforms=[transform]))

            publisher.create_timer(0.1, publish)
            ready.set()
            while not stop.is_set():
                executor.spin_once(timeout_sec=0.1)
        finally:
            executor.shutdown()
            for node in nodes:
                node.destroy_node()
            context.try_shutdown()

    thread = threading.Thread(target=run_nodes)
    thread.start()
    try:
        if not ready.wait(8):
            raise RuntimeError("Fixture publishers failed to start")
        with LiveObserver(source_id=f"paired-{scenario}") as observer:
            for index, item in enumerate(observer.snapshots()):
                emit({"snapshot": item.model_dump(mode="json")})
                if index == 4:
                    break
    finally:
        stop.set()
        thread.join(timeout=8)
        if thread.is_alive():
            raise RuntimeError("Fixture publishers failed to stop")


if __name__ == "__main__":
    main()
