"""Measure one-shot Doctor against 100 synthetic publishers in isolated ROS."""

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import rclpy
from rclpy.executors import ExternalShutdownException
from rclpy.node import Node
from std_msgs.msg import UInt32

TOPIC_COUNT = 100
SAMPLE_SECONDS = 10
DEADLINE_SECONDS = 15


def publish() -> None:
    rclpy.init()
    node = Node("doctor_scale_fixture")
    try:
        publishers = [
            node.create_publisher(UInt32, f"/scale/fixture_{index:03d}", 5)
            for index in range(TOPIC_COUNT)
        ]

        def tick() -> None:
            for index, publisher in enumerate(publishers):
                publisher.publish(UInt32(data=index))

        node.create_timer(0.5, tick)
        print("ready", flush=True)
        rclpy.spin(node)
    except ExternalShutdownException:
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


def rule(
    folder: Path, name: str, index: int, compare: str, limit: int, severity: str
) -> Path:
    path = folder / f"{name}.yaml"
    path.write_text(
        f"version: 1\nid: CUSTOM-SCALE-{name.upper()}\ntitle: Fixture topic rate\n"
        f"severity: {severity}\nmetric: topic_rate_hz\ntopic: /scale/fixture_{index:03d}\n"
        f"compare: {compare}\nlimit: {limit}\ncheck: Inspect the fixture publisher.\n",
        encoding="utf-8",
    )
    return path


def verify() -> None:
    if {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise SystemExit("Run this fixture with Docker --network none")

    with TemporaryDirectory(prefix="roslens-doctor-scale-") as directory:
        work = Path(directory)
        healthy = rule(work, "control", 0, "above", 1, "info")
        fault = rule(work, "fault", TOPIC_COUNT - 1, "below", 5, "error")
        with subprocess.Popen(
            [sys.executable, __file__, "--publish"], stdout=subprocess.PIPE, text=True
        ) as publisher:
            try:
                assert publisher.stdout is not None
                assert publisher.stdout.readline().strip() == "ready"
                started = time.monotonic()
                report = subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "lens_cli.main",
                        "doctor",
                        "--live",
                        "--window",
                        f"{SAMPLE_SECONDS}s",
                        "--rule-file",
                        str(healthy),
                        "--rule-file",
                        str(fault),
                        "--json",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=DEADLINE_SECONDS,
                    check=False,
                )
                elapsed = time.monotonic() - started
            finally:
                publisher.terminate()
                publisher.wait(timeout=5)

        assert report.returncode == 1 and report.stdout, (
            report.returncode,
            report.stderr,
            report.stdout,
        )
        result = json.loads(report.stdout)
        evidence = {
            item["rule_id"]: item["evidence"][0]["payload"]
            for item in result["findings"]
            if item["rule_id"].startswith("CUSTOM-")
        }
        assert evidence.keys() == {"CUSTOM-SCALE-CONTROL", "CUSTOM-SCALE-FAULT"}, (
            evidence
        )
        for measurement in evidence.values():
            assert measurement["window_s"] == SAMPLE_SECONDS, measurement
            assert 1 <= measurement["measured"] <= 3, measurement
        assert SAMPLE_SECONDS <= elapsed <= DEADLINE_SECONDS, elapsed
        print(
            json.dumps(
                {
                    "distro": os.environ.get("ROS_DISTRO"),
                    "rmw": os.environ.get("RMW_IMPLEMENTATION"),
                    "publisher_topics": TOPIC_COUNT,
                    "sampling_seconds": SAMPLE_SECONDS,
                    "elapsed_seconds": round(elapsed, 3),
                    "observed_hz": evidence["CUSTOM-SCALE-FAULT"]["measured"],
                }
            )
        )


if __name__ == "__main__":
    publish() if sys.argv[1:] == ["--publish"] else verify()
