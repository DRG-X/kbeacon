"""Observe a released ROS executable while exercising one public interface."""

from __future__ import annotations

import json
import math
import os
import signal
import socket
import struct
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

import rclpy
import yaml
from diagnostic_msgs.msg import DiagnosticArray, DiagnosticStatus
from geometry_msgs.msg import Twist
from lens_agent.live import LiveObserver
from rclpy.executors import ExternalShutdownException
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from sensor_msgs.msg import Imu, JointState, LaserScan, PointCloud2, PointField
from std_msgs.msg import String
from tf2_msgs.msg import TFMessage

URDF = """<robot name="fixture">
<link name="base_link"/>
<link name="sensor_link"/>
<joint name="fixed_sensor" type="fixed">
  <parent link="base_link"/><child link="sensor_link"/><origin xyz="0 0 1"/>
</joint>
<link name="tool_link"/>
<joint name="probe_joint" type="revolute">
  <parent link="base_link"/><child link="tool_link"/><axis xyz="0 0 1"/>
  <limit lower="-1" upper="1" effort="1" velocity="1"/>
</joint>
</robot>"""
INPUT = "/fixture_input"
OUTPUT = "/fixture_output"


@dataclass(frozen=True)
class Case:
    package: str
    executable: str
    repository: str
    primary_result: str


CASES = {
    "robot-state": Case(
        "robot_state_publisher",
        "robot_state_publisher",
        "ros/robot_state_publisher",
        "A fixed sensor transform has base_link as its parent.",
    ),
    "joint-state": Case(
        "joint_state_publisher",
        "joint_state_publisher",
        "ros/joint_state_publisher",
        "The declared revolute joint appears in a published JointState.",
    ),
    "topic-relay": Case(
        "topic_tools",
        "relay",
        "ros-tooling/topic_tools",
        "A fixture String arrives unchanged on the relay output.",
    ),
    "twist-mux": Case(
        "twist_mux",
        "twist_mux",
        "ros-teleop/twist_mux",
        "The configured simulated Twist source reaches the output.",
    ),
    "diagnostic-aggregator": Case(
        "diagnostic_aggregator",
        "aggregator_node",
        "ros/diagnostics",
        "A submitted healthy sensor status appears in the aggregate array.",
    ),
    "imu-filter": Case(
        "imu_filter_madgwick",
        "imu_filter_madgwick_node",
        "CCNYRoboticsLab/imu_tools",
        "A stationary IMU yields a normalized orientation on the filtered stream.",
    ),
    "laser-filter": Case(
        "laser_filters",
        "scan_to_scan_filter_chain",
        "ros-perception/laser_filters",
        "The range filter replaces an out-of-range reading and preserves the valid one.",
    ),
    "pointcloud-scan": Case(
        "pointcloud_to_laserscan",
        "pointcloud_to_laserscan_node",
        "ros-perception/pointcloud_to_laserscan",
        "A point one meter in front of the sensor yields a one-meter laser reading.",
    ),
}


def parameters(case: str) -> dict:
    return {
        "robot-state": {"robot_description": URDF},
        "twist-mux": {
            "use_stamped": False,
            "topics": {"fixture": {"topic": INPUT, "timeout": 0.5, "priority": 10}},
        },
        "imu-filter": {"use_mag": False, "publish_tf": False},
        "laser-filter": {
            "filter1": {
                "name": "range",
                "type": "laser_filters/LaserScanRangeFilter",
                "params": {
                    "use_message_range_limits": False,
                    "lower_threshold": 0.2,
                    "upper_threshold": 8.0,
                    "lower_replacement_value": 9.0,
                    "upper_replacement_value": 9.0,
                },
            },
        },
        "pointcloud-scan": {
            "range_min": 0.1,
            "range_max": 8.0,
            "min_height": -0.3,
            "max_height": 0.3,
        },
    }.get(case, {})


def argv(case: str, root: Path) -> list[str]:
    details = CASES[case]
    command = ["ros2", "run", details.package, details.executable]
    if case == "joint-state":
        model = root / "fixture.urdf"
        model.write_text(URDF)
        return [*command, str(model)]
    if case == "topic-relay":
        return [*command, INPUT, OUTPUT]
    arguments = {
        "twist-mux": ["-r", f"cmd_vel_out:={OUTPUT}"],
        "imu-filter": ["-r", f"imu/data_raw:={INPUT}", "-r", f"imu/data:={OUTPUT}"],
        "laser-filter": ["-r", f"scan:={INPUT}", "-r", f"scan_filtered:={OUTPUT}"],
        "pointcloud-scan": ["-r", f"cloud_in:={INPUT}", "-r", f"scan:={OUTPUT}"],
    }.get(case, [])
    if values := parameters(case):
        config = root / "parameters.yaml"
        config.write_text(yaml.safe_dump({"/**": {"ros__parameters": values}}))
        arguments.extend(("--params-file", str(config)))
    return [*command, "--ros-args", *arguments] if arguments else command


def drive(case: str, ready: Path) -> None:
    rclpy.init()
    node = rclpy.create_node("doctor_corpus_source")
    sensor_qos = QoSProfile(depth=10, reliability=ReliabilityPolicy.BEST_EFFORT)

    def watch(message_type, topic, verify, qos=10):
        def receive(message):
            if not ready.is_file() and verify(message):
                ready.touch()

        node.create_subscription(message_type, topic, receive, qos)

    def publish(message_type, topic, make):
        publisher = node.create_publisher(message_type, topic, 10)
        node.create_timer(0.1, lambda: publisher.publish(make()))

    def echo_twist():
        message = Twist()
        message.linear.x = 0.25
        return message

    def status_message():
        return DiagnosticArray(
            status=[
                DiagnosticStatus(
                    name="fixture_sensor", message="Normal", level=DiagnosticStatus.OK
                )
            ]
        )

    def stationary_imu():
        message = Imu()
        message.header.frame_id = "fixture_imu"
        message.header.stamp = node.get_clock().now().to_msg()
        message.linear_acceleration.z = 9.81
        return message

    def scan():
        message = LaserScan(
            angle_min=-0.1,
            angle_max=0.1,
            angle_increment=0.1,
            range_min=0.01,
            range_max=8.0,
            ranges=[0.1, 2.0, 7.0],
        )
        message.header.frame_id = "fixture_laser"
        message.header.stamp = node.get_clock().now().to_msg()
        return message

    def cloud():
        message = PointCloud2(
            height=1,
            width=1,
            point_step=12,
            row_step=12,
            is_dense=True,
            fields=[
                PointField(
                    name=name, offset=4 * index, datatype=PointField.FLOAT32, count=1
                )
                for index, name in enumerate("xyz")
            ],
            data=list(struct.pack("<fff", 1.0, 0.0, 0.0)),
        )
        message.header.frame_id = "fixture_laser"
        message.header.stamp = node.get_clock().now().to_msg()
        return message

    if case == "robot-state":
        watch(
            TFMessage,
            "/tf_static",
            lambda msg: any(
                transform.child_frame_id == "sensor_link"
                and transform.header.frame_id == "base_link"
                for transform in msg.transforms
            ),
            QoSProfile(depth=1, durability=DurabilityPolicy.TRANSIENT_LOCAL),
        )
    elif case == "joint-state":
        watch(JointState, "/joint_states", lambda msg: "probe_joint" in msg.name)
    elif case == "topic-relay":
        watch(String, OUTPUT, lambda msg: msg.data == "roslens_fixture")
        publish(String, INPUT, lambda: String(data="roslens_fixture"))
    elif case == "twist-mux":
        watch(Twist, OUTPUT, lambda msg: msg.linear.x == 0.25)
        publish(Twist, INPUT, echo_twist)
    elif case == "diagnostic-aggregator":
        watch(
            DiagnosticArray,
            "/diagnostics_agg",
            lambda msg: any(
                item.name.endswith("/fixture_sensor")
                and item.level == DiagnosticStatus.OK
                for item in msg.status
            ),
        )
        publish(DiagnosticArray, "/diagnostics", status_message)
    elif case == "imu-filter":
        watch(
            Imu,
            OUTPUT,
            lambda msg: (
                msg.header.frame_id == "fixture_imu"
                and math.isclose(
                    math.hypot(
                        msg.orientation.x,
                        msg.orientation.y,
                        msg.orientation.z,
                        msg.orientation.w,
                    ),
                    1.0,
                    abs_tol=1e-5,
                )
            ),
            sensor_qos,
        )
        publish(Imu, INPUT, stationary_imu)
    elif case == "laser-filter":
        watch(
            LaserScan,
            OUTPUT,
            lambda msg: list(msg.ranges[:2]) == [9.0, 2.0],
            sensor_qos,
        )
        publish(LaserScan, INPUT, scan)
    elif case == "pointcloud-scan":
        watch(LaserScan, OUTPUT, lambda msg: 1.0 in msg.ranges, sensor_qos)
        publish(PointCloud2, INPUT, cloud)
    try:
        rclpy.spin(node)
    except ExternalShutdownException:
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


def collect(case: str) -> None:
    source = "public-" + case
    with TemporaryDirectory(prefix="roslens-doctor-corpus-") as directory:
        root = Path(directory)
        ready = root / "ready"
        app_log_path = root / "application.log"
        with app_log_path.open("w+") as app_log:
            app = subprocess.Popen(
                argv(case, root),
                stdout=app_log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
            driver = subprocess.Popen(
                [sys.executable, __file__, "drive", case, str(ready)],
                start_new_session=True,
            )
            try:
                deadline = time.monotonic() + 18
                while not ready.is_file():
                    if app.poll() is not None or driver.poll() is not None:
                        raise RuntimeError(
                            "The application or its fixture exited before readiness"
                        )
                    if time.monotonic() > deadline:
                        raise RuntimeError(
                            "The expected application output was not observed in 18 s"
                        )
                    time.sleep(0.1)
                if app.poll() is not None:
                    raise RuntimeError("The application did not remain active")
                with LiveObserver(source_id=source, discovery_seconds=34) as observer:
                    snapshot = next(observer.snapshots())
                if app.poll() is not None or driver.poll() is not None:
                    raise RuntimeError(
                        "The scenario exited before the observation completed"
                    )
                print(
                    json.dumps(
                        {
                            "case": case,
                            "upstream": f"https://github.com/{CASES[case].repository}",
                            "readiness": CASES[case].primary_result,
                            "snapshot": snapshot.model_dump(mode="json"),
                            "rmw": os.environ.get("RMW_IMPLEMENTATION"),
                        }
                    )
                )
            except Exception:
                app_log.seek(0)
                print(app_log.read()[-7000:], file=sys.stderr)
                raise
            finally:
                for process in (app, driver):
                    try:
                        os.killpg(process.pid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass
                    try:
                        process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        os.killpg(process.pid, signal.SIGKILL)
                        process.wait(timeout=3)


if __name__ == "__main__":
    if {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise SystemExit(
            "Run the application corpus with an isolated loopback interface"
        )
    if len(sys.argv) == 4 and sys.argv[1] == "drive" and sys.argv[2] in CASES:
        drive(sys.argv[2], Path(sys.argv[3]))
    elif len(sys.argv) == 2 and sys.argv[1] in CASES:
        collect(sys.argv[1])
    else:
        raise SystemExit("Choose one of " + ", ".join(CASES))
