"""Capture correlated events and independent timings across a live ROS 2 relay."""

import json
import socket
import time
from statistics import quantiles

import rclpy
from rclpy.context import Context
from rclpy.executors import SingleThreadedExecutor
from rclpy.node import Node
from std_msgs.msg import Int32

STAGES = ("publish", "relay_receive", "relay_publish", "sink_receive")
TRACES = 40


def record() -> dict:
    context = Context()
    rclpy.init(args=[], context=context)
    executor = SingleThreadedExecutor(context=context)
    source = Node("pipeline_source", context=context)
    relay = Node("pipeline_relay", context=context)
    sink = Node("pipeline_sink", context=context)
    in_topic = "/roslens_fixture_pipeline/in"
    out_topic = "/roslens_fixture_pipeline/out"
    inbound = source.create_publisher(Int32, in_topic, 10)
    outbound = relay.create_publisher(Int32, out_topic, 10)
    evidence = []
    ground_truth: dict[int, dict[str, int]] = {}

    def event(sequence: int, stage: str) -> None:
        ground_truth.setdefault(sequence, {})[stage] = time.perf_counter_ns()
        evidence.append(
            {
                "correlation_id": str(sequence),
                "stage": stage,
                "timestamp_ns": time.clock_gettime_ns(time.CLOCK_MONOTONIC),
                "clock_domain": "fixture_monotonic",
            }
        )

    def forward(message: Int32) -> None:
        event(message.data, "relay_receive")
        # An intentional delay models a bounded processing stage in the fixture.
        time.sleep(0.012 + (message.data % 5) * 0.002)
        event(message.data, "relay_publish")
        outbound.publish(message)

    def receive(message: Int32) -> None:
        event(message.data, "sink_receive")

    relay.create_subscription(Int32, in_topic, forward, 10)
    sink.create_subscription(Int32, out_topic, receive, 10)
    nodes = (source, relay, sink)
    for node in nodes:
        executor.add_node(node)
    try:
        deadline = time.monotonic() + 10
        while not (
            inbound.get_subscription_count() and outbound.get_subscription_count()
        ):
            if time.monotonic() >= deadline:
                raise RuntimeError("Pipeline topics did not discover their subscribers")
            executor.spin_once(timeout_sec=0.05)
        for sequence in range(TRACES):
            event(sequence, "publish")
            inbound.publish(Int32(data=sequence))
            deadline = time.monotonic() + 2
            while "sink_receive" not in ground_truth[sequence]:
                if time.monotonic() >= deadline:
                    raise RuntimeError(
                        f"Pipeline delivery timed out on trace {sequence}"
                    )
                executor.spin_once(timeout_sec=0.05)
    finally:
        executor.shutdown()
        for node in reversed(nodes):
            node.destroy_node()
        context.try_shutdown()

    expected = {}
    pairs = list(zip(STAGES[:-1], STAGES[1:], strict=True)) + [(STAGES[0], STAGES[-1])]
    for start, end in pairs:
        milliseconds = [(row[end] - row[start]) / 1e6 for row in ground_truth.values()]
        cuts = quantiles(milliseconds, n=100, method="inclusive")
        expected[f"{start} → {end}"] = {
            "p50": cuts[49],
            "p95": cuts[94],
            "p99": cuts[98],
        }
    return {
        "capture": {
            "spec": {"name": "Jazzy live relay", "stages": STAGES},
            "events": evidence,
        },
        "ground_truth_ms": expected,
    }


if __name__ == "__main__":
    if {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise SystemExit("Run this fixture in a network-disabled container")
    print(json.dumps(record()))
