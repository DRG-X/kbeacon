"""Check that rclpy applies the exact key and ignores the misspelled key."""

from pathlib import Path

import rclpy
from name_probe.source import NameProbe


def main() -> None:
    config = Path(__file__).resolve().parent / "name_probe" / "config"
    for name, expected in (("healthy", 4), ("fault", 2)):
        rclpy.init(args=["--ros-args", "--params-file", str(config / f"{name}.yaml")])
        try:
            node = NameProbe()
            try:
                actual = node.get_parameter("pulse_count").value
                assert actual == expected
                assert node.has_parameter("use_sim_time")
                assert not node.has_parameter("pusle_count")
                print(f"{name}: {node.get_fully_qualified_name()} pulse_count={actual}")
            finally:
                node.destroy_node()
        finally:
            rclpy.try_shutdown()


if __name__ == "__main__":
    main()
