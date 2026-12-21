"""Reproduce healthy and faulty YAML overrides on a sourced ROS 2 installation."""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import rclpy
from batch_probe.source import BatchProbe
from rclpy.exceptions import InvalidParameterTypeException
from rclpy.node import Node
from rclpy.qos_overriding_options import QoSOverridingOptions
from std_msgs.msg import String


@contextmanager
def probe(*args: str) -> Iterator[Node]:
    humble = os.environ.get("ROS_DISTRO") == "humble"
    rclpy.init(args=["--ros-args", *args])
    try:
        node = Node("batch_probe", namespace="/lab") if humble else BatchProbe()
        try:
            if humble:
                # Humble looks up overrides before adding the declaration namespace.
                node.declare_parameters(
                    "",
                    [
                        ("timing.pulse_count", -2),
                        ("timing.period_s", 0.5),
                        ("timing.enabled", True),
                        ("timing.mode", "automatic"),
                        ("warmup_s", 1.5),
                    ],
                )
            yield node
        finally:
            node.destroy_node()
    finally:
        rclpy.try_shutdown()


def main() -> None:
    config = Path(__file__).resolve().parent / "batch_probe" / "config"
    with probe("--params-file", str(config / "healthy.yaml")) as node:
        expected = {
            "timing.pulse_count": 4,
            "timing.period_s": 0.75,
            "timing.enabled": False,
            "timing.mode": "manual",
            "warmup_s": 2.5,
        }
        actual = {key: node.get_parameter(key).value for key in expected}
        assert actual == expected, actual
        assert node.get_fully_qualified_name() == "/lab/batch_probe"
        node.create_publisher(
            String,
            "/batch_status",
            10,
            qos_overriding_options=QoSOverridingOptions.with_default_policies(),
        )
        assert (
            node.get_parameter("qos_overrides./batch_status.publisher.depth").value == 7
        )
        print(f"healthy: {actual}")
        print("nested QoS override applied depth 7 on /batch_status")

    with probe("--params-file", str(config / "key_fault.yaml")) as node:
        assert node.get_parameter("timing.pulse_count").value == -2
        assert not node.has_parameter("timing.pusle_count")
        print("key_fault: timing.pulse_count retained its default of -2")

    for key, args in (
        ("timing.pulse_count", ("--params-file", str(config / "type_fault.yaml"))),
        ("warmup_s", ("--param", "warmup_s:=2")),
    ):
        try:
            with probe(*args):
                raise AssertionError(f"Unexpectedly accepted the override for {key}")
        except InvalidParameterTypeException as error:
            assert key in str(error)
            print(f"type_fault: {key} rejected the wrong override type")


if __name__ == "__main__":
    main()
