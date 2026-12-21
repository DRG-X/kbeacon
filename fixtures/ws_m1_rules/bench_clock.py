"""Measure live observer CPU and check clock sampling against a publisher counter."""

import json
import statistics
import subprocess
import sys
import time
from contextlib import ExitStack
from tempfile import TemporaryFile

import rclpy
from lens_agent.live import LiveObserver
from rclpy.node import Node
from rclpy.signals import SignalHandlerOptions
from rosgraph_msgs.msg import Clock
from std_msgs.msg import String

_RATE = 320


def publish() -> None:
    rclpy.init(signal_handler_options=SignalHandlerOptions.NO)
    node = Node("clock_fixture")
    clock = node.create_publisher(Clock, "/clock", 5)
    for index in range(80):
        node.create_publisher(String, f"/fixture/idle_{index}", 5)
    count = 0
    value = 0
    started = time.monotonic()

    def tick() -> None:
        nonlocal count, value
        count += 1
        value += 1_000_000_000 // _RATE
        if count == _RATE * 7:
            value -= 2_000_000_000
        message = Clock()
        message.clock.sec, message.clock.nanosec = divmod(value, 1_000_000_000)
        clock.publish(message)

    node.create_timer(1 / _RATE, tick)
    node.create_timer(
        1, lambda: print(json.dumps([time.monotonic() - started, count]), flush=True)
    )
    try:
        rclpy.spin(node)
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


def measure() -> None:
    with ExitStack() as stack:
        log = stack.enter_context(TemporaryFile())
        publisher = stack.enter_context(
            subprocess.Popen([sys.executable, __file__, "publish"], stdout=log)
        )
        stack.callback(publisher.terminate)
        started = time.monotonic()
        observer = stack.enter_context(LiveObserver(source_id="clock-fixture"))
        cpus = []
        rates = []
        saw_jump = False
        for graph in observer.snapshots():
            elapsed = time.monotonic() - started
            if elapsed > 12:
                clock = next(item for item in graph.topics if item.name == "/clock")
                assert clock.stats is not None and graph.monitoring is not None
                rates.append(clock.stats.hz_avg)
                if graph.monitoring.cpu_percent is not None:
                    cpus.append(graph.monitoring.cpu_percent)
                saw_jump |= graph.clock.backward_jump is not None
            if elapsed > 24:
                break
        assert publisher.poll() is None
        assert saw_jump, "the simulated clock jump was missed"
        assert len(rates) >= 10 and cpus
        log.seek(0)
        samples = [json.loads(line) for line in log if line.strip()]
        (start, first), (end, last) = samples[3], samples[-1]
        published = (last - first) / (end - start)
        observed = statistics.mean(rates)
        print(
            json.dumps(
                {
                    "publish_hz": published,
                    "observed_hz": observed,
                    "cpu_mean_percent": statistics.mean(cpus),
                    "cpu_peak_percent": max(cpus),
                    "backward_jump": saw_jump,
                }
            ),
            flush=True,
        )
        assert abs(observed - published) / published <= 0.08


if __name__ == "__main__":
    publish() if sys.argv[1:] == ["publish"] else measure()
