"""Compare the launch fixture with ROS graph and parameter evidence."""

import argparse
import signal
import socket
import subprocess
import time
from pathlib import Path

import rclpy
from rcl_interfaces.msg import ParameterType
from rcl_interfaces.srv import GetParameters


def main() -> None:
    if {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise SystemExit("Run the fixture inside a network-disabled ROS container")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "launch_file",
        nargs="?",
        type=Path,
        default=Path(__file__).with_name("launch_graph_probe")
        / "launch/talker.launch.py",
    )
    with subprocess.Popen(
        ["ros2", "launch", str(parser.parse_args().launch_file)]
    ) as launch:
        rclpy.init(args=[])
        observer = rclpy.create_node("launch_graph_probe", enable_rosout=False)
        try:
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline and launch.poll() is None:
                publishers = observer.get_publishers_info_by_topic("/lab/telemetry")
                if any(
                    (item.node_name, item.node_namespace) == ("stream", "/lab")
                    for item in publishers
                ):
                    break
                rclpy.spin_once(observer, timeout_sec=0.25)
            else:
                raise AssertionError("The configured publisher was not observed")
            assert not observer.get_publishers_info_by_topic("/lab/chatter")
            client = observer.create_client(GetParameters, "/lab/stream/get_parameters")
            assert client.wait_for_service(timeout_sec=5)
            future = client.call_async(GetParameters.Request(names=["use_sim_time"]))
            rclpy.spin_until_future_complete(observer, future, timeout_sec=5)
            assert future.done()
            (value,) = future.result().values
            assert value.type == ParameterType.PARAMETER_BOOL and value.bool_value
            print(
                "Observed /lab/stream publishing /lab/telemetry with use_sim_time=true"
            )
        finally:
            observer.destroy_node()
            rclpy.try_shutdown()
            if launch.poll() is None:
                launch.send_signal(signal.SIGINT)
                try:
                    launch.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    launch.kill()
                    launch.wait(timeout=5)


if __name__ == "__main__":
    main()
