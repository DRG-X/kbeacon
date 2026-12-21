"""Run the same explicitly typed declarations and files as the scanner."""

from pathlib import Path

import rclpy
from rclpy.exceptions import InvalidParameterTypeException
from typed_probe.source import TypedProbe


def verify(case: str, invalid: str | None = None) -> None:
    config = Path(__file__).parent / "typed_probe" / "config" / f"{case}.yaml"
    rclpy.init(args=["--ros-args", "--params-file", str(config)])
    try:
        try:
            node = TypedProbe()
        except InvalidParameterTypeException as error:
            assert invalid is not None and invalid in str(error), error
            print(f"{case}: ROS rejected the type of {invalid}")
            return
        try:
            assert invalid is None, f"ROS accepted the wrong type for {invalid}"
            assert node.get_parameter("gain").value == 0.75
            if case == "healthy":
                assert node.get_parameter("ticks").value == 4
            else:
                assert not node.has_parameter("tics")
                assert node.has_parameter("ticks")
            print(f"{case}: explicit numeric declarations verified")
        finally:
            node.destroy_node()
    finally:
        rclpy.try_shutdown()


if __name__ == "__main__":
    verify("healthy")
    verify("key_fault")
    verify("integer_fault", "ticks")
    verify("double_fault", "gain")
