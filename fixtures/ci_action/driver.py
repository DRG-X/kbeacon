"""Publish a synthetic heartbeat and observe a controlled ROS QoS mismatch."""

import argparse
import os
import socket
from threading import Event, Thread

import rclpy
from lens_agent.live import LiveObserver
from rclpy.context import Context
from rclpy.executors import SingleThreadedExecutor
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy
from std_msgs.msg import String

TOPIC = "/fixture_qos"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scenario", choices=("healthy", "fault"))
    fault = parser.parse_args().scenario == "fault"
    if {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise SystemExit("Use a network-disabled fixture container")

    context = Context()
    rclpy.init(args=[], context=context)
    source = Node("fixture_qos_publisher", context=context)
    sink = Node("fixture_qos_subscriber", context=context)
    executor = SingleThreadedExecutor(context=context)
    executor.add_node(source)
    executor.add_node(sink)
    writer = source.create_publisher(
        String,
        TOPIC,
        QoSProfile(
            depth=10,
            reliability=ReliabilityPolicy.BEST_EFFORT
            if fault
            else ReliabilityPolicy.RELIABLE,
        ),
    )
    received = Event()
    sink.create_subscription(String, TOPIC, lambda _: received.set(), 10)
    source.create_timer(0.1, lambda: writer.publish(String(data="fixture")))

    stop = Event()

    def spin() -> None:
        while not stop.is_set():
            executor.spin_once(timeout_sec=0.1)

    worker = Thread(target=spin)
    worker.start()
    try:
        if not fault and not received.wait(10):
            raise RuntimeError("Healthy sink did not receive a heartbeat")
        with LiveObserver(
            source_id=os.environ["ROSLENS_CI_RUN_ID"], discovery_seconds=4
        ) as observer:
            for snapshot in observer.snapshots():
                if not worker.is_alive() or (fault and received.is_set()):
                    raise RuntimeError("Unexpected ROS fixture endpoint behavior")
                print(snapshot.model_dump_json(), flush=True)
    finally:
        stop.set()
        worker.join()
        executor.shutdown()
        source.destroy_node()
        sink.destroy_node()
        context.try_shutdown()


if __name__ == "__main__":
    main()
