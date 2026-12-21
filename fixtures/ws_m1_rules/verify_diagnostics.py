"""Verify ROS diagnostic topics through the live and one-shot observer entry points."""

import signal
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread

import rclpy
from diagnostic_msgs.msg import DiagnosticArray, DiagnosticStatus, KeyValue
from lens_core.models import Snapshot
from lens_server.store import SnapshotStore
from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from verify_node_exit import wait_for

NAME = "/Robot/Drive/Motor"
HARDWARE = "fixture-serial-not-for-snapshots"
SECRET = "fixture-value-not-for-snapshots"


def diagnostic(level, message: str) -> DiagnosticArray:
    status = DiagnosticStatus(
        name=NAME,
        level=level,
        message=message,
        hardware_id=HARDWARE,
        values=[
            KeyValue(key="Motor speed", value="5 rpm"),
            KeyValue(key="api_key", value=SECRET),
        ],
    )
    return DiagnosticArray(status=[status])


def levels(snapshot: Snapshot) -> dict[str, str]:
    return {
        status.topic: status.level
        for status in snapshot.diagnostics
        if status.name == NAME
    }


def verify(snapshot: Snapshot) -> None:
    assert levels(snapshot) == {"/diagnostics": "ok", "/diagnostics_agg": "warning"}
    assert len(snapshot.diagnostics) == 2
    for status in snapshot.diagnostics:
        assert status.received_at <= snapshot.ts
        assert {pair.key: pair.value for pair in status.values} == {
            "Motor speed": "5 rpm",
            "api_key": "<redacted>",
        }
    serialized = snapshot.model_dump_json()
    assert HARDWARE not in serialized and SECRET not in serialized


def main() -> None:
    rclpy.init()
    node = Node("diagnostics_fixture")
    store = SnapshotStore()
    try:
        raw = node.create_publisher(DiagnosticArray, "/diagnostics", 10)
        aggregated = node.create_publisher(
            DiagnosticArray,
            "/diagnostics_agg",
            QoSProfile(
                depth=1,
                durability=DurabilityPolicy.TRANSIENT_LOCAL,
                reliability=ReliabilityPolicy.RELIABLE,
            ),
        )
        aggregated.publish(diagnostic(DiagnosticStatus.WARN, "Aggregated warning"))
        with subprocess.Popen(
            [
                sys.executable,
                "-m",
                "lens_agent.live",
                "--source-id",
                "diagnostics-fixture",
            ],
            stdout=subprocess.PIPE,
            bufsize=0,
        ) as observer:
            try:
                wait_for(
                    observer,
                    store,
                    lambda snapshot: (
                        levels(snapshot) == {"/diagnostics_agg": "warning"}
                        and raw.get_subscription_count() > 0
                    ),
                )
                raw.publish(diagnostic(DiagnosticStatus.ERROR, "Drive fault"))
                wait_for(
                    observer,
                    store,
                    lambda snapshot: levels(snapshot).get("/diagnostics") == "error",
                )
                raw.publish(diagnostic(DiagnosticStatus.OK, "Drive recovered"))
                verify(
                    wait_for(
                        observer,
                        store,
                        lambda snapshot: levels(snapshot).get("/diagnostics") == "ok",
                    )
                )
                observer.send_signal(signal.SIGINT)
                assert observer.wait(timeout=5) == 0
            finally:
                if observer.poll() is None:
                    observer.kill()
                    observer.wait(timeout=5)

        stop = Event()
        healthy = diagnostic(DiagnosticStatus.OK, "Drive recovered")

        def publish() -> None:
            while not stop.wait(0.1):
                raw.publish(healthy)

        worker = Thread(target=publish)
        worker.start()
        try:
            with TemporaryDirectory(prefix="roslens-diagnostics-") as directory:
                report = Path(directory) / "scan.json"
                subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "lens_agent.snapshot",
                        "--source-id",
                        "diagnostics-fixture",
                        "--discovery-seconds",
                        "6",
                        "--output",
                        str(report),
                    ],
                    check=True,
                    timeout=15,
                )
                snapshot = Snapshot.model_validate_json(report.read_bytes())
                verify(snapshot)
        finally:
            stop.set()
            worker.join()
        print(
            f"{snapshot.rmw}: live and one-shot ROS diagnostics matched and redacted the fixture"
        )
    finally:
        store.close()
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
