"""Verify sustained CPU detection on a synthetic, PID-mapped ROS node."""

import hashlib
import signal
import subprocess
import sys
import threading
import time
from contextlib import ExitStack

from lens_server.store import SnapshotStore
from live_rules import require_isolation
from verify import stop
from verify_timing import lines_from, wait_for

NODE = "/fixture_cpu_probe"
SOURCE = "fixture-process-cpu"


def worker() -> None:
    import rclpy
    from rclpy.executors import SingleThreadedExecutor
    from rclpy.node import Node
    from rclpy.signals import SignalHandlerOptions

    rclpy.init(args=sys.argv[2:], signal_handler_options=SignalHandlerOptions.NO)
    node = Node("cpu_probe", enable_rosout=False)
    executor = SingleThreadedExecutor()
    executor.add_node(node)
    running = threading.Event()
    shutdown = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: shutdown.set())

    def update() -> None:
        for command in sys.stdin:
            if command.strip() == "busy":
                running.set()
            else:
                running.clear()
            print(time.monotonic(), flush=True)

    def workload() -> None:
        payload = bytes(256 * 1024)
        while not shutdown.is_set():
            if running.wait(timeout=0.1):
                hashlib.sha256(payload).digest()

    threading.Thread(target=update, daemon=True).start()
    load = threading.Thread(target=workload)
    load.start()
    try:
        while not shutdown.is_set():
            executor.spin_once(timeout_sec=0.1)
    finally:
        shutdown.set()
        load.join()
        executor.shutdown()
        node.destroy_node()
        rclpy.try_shutdown()


def verify_cpu() -> None:
    with ExitStack() as stack:
        fixture = stack.enter_context(
            subprocess.Popen(
                [
                    sys.executable,
                    __file__,
                    "--worker",
                    "--ros-args",
                    "-r",
                    f"__node:={NODE[1:]}",
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                text=True,
            )
        )
        stack.callback(stop, fixture)
        observer = stack.enter_context(
            subprocess.Popen(
                [sys.executable, "-m", "lens_agent.live", "--source-id", SOURCE],
                stdout=subprocess.PIPE,
                text=True,
            )
        )
        stack.callback(stop, observer)
        assert fixture.stdin is not None and fixture.stdout is not None
        assert observer.stdout is not None
        responses = lines_from(fixture.stdout)
        samples = lines_from(observer.stdout)
        store = SnapshotStore()
        stack.callback(store.close)

        def command(mode):
            print(mode, file=fixture.stdin, flush=True)
            response = responses.get(timeout=3)
            assert response is not None
            return float(response)

        def idle(snapshot):
            return any(
                node.fqn == NODE
                and node.pid == fixture.pid
                and node.cpu_percent is not None
                and node.cpu_percent < 20
                for node in snapshot.nodes
            )

        def active_finding():
            return next(
                (
                    finding
                    for finding in store.findings(SOURCE)
                    if finding.rule_id == "PERF-006" and NODE in finding.entities
                ),
                None,
            )

        wait_for(samples, store, time.monotonic() + 30, idle, "mapped idle CPU")
        assert active_finding() is None
        started = command("busy")
        detected = wait_for(
            samples,
            store,
            started + 65,
            lambda _: active_finding() is not None,
            "sustained CPU finding",
        )
        elapsed = time.monotonic() - started
        assert elapsed >= 30
        measured = next(node for node in detected.nodes if node.fqn == NODE)
        finding = active_finding()
        assert finding is not None and finding.evidence
        assert (
            measured.pid == fixture.pid
            and measured.cpu_percent is not None
            and measured.cpu_percent > 90
        )
        recovered = command("idle")
        wait_for(
            samples,
            store,
            recovered + 20,
            lambda sample: idle(sample) and active_finding() is None,
            "resolved CPU finding and mapped idle process",
        )
        assert any(
            item.id == finding.id and item.status == "resolved"
            for item in store.findings(SOURCE, include_resolved=True)
        )
        print(
            f"{detected.ros_distro} {detected.rmw} PERF-006 opened after {elapsed:.3f}s at {measured.cpu_percent:.2f}% and resolved on idle recovery",
            flush=True,
        )


if __name__ == "__main__":
    require_isolation()
    if sys.argv[1:2] == ["--worker"]:
        worker()
    else:
        verify_cpu()
