"""Publish benign status samples from a fixed timer in an isolated ROS domain."""

import argparse
import signal
import socket
import threading
import time

import rclpy
from rclpy.node import Node
from rclpy.signals import SignalHandlerOptions
from std_msgs.msg import String


class TimerRateProbe(Node):
    def __init__(self, delay: float) -> None:
        super().__init__("timer_rate_probe", namespace="/lab")
        self._delay = delay
        self._publisher = self.create_publisher(String, "/lab/timer_rate", 10)
        self._timer = self.create_timer(0.05, self._tick)

    def _tick(self) -> None:
        time.sleep(self._delay)
        self._publisher.publish(String(data="sample"))


def main() -> None:
    if {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise SystemExit("Run the timer fixture in a network-disabled ROS container")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=["healthy", "fault"])
    args = parser.parse_args()
    rclpy.init(args=[], signal_handler_options=SignalHandlerOptions.NO)
    stopping = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    node = TimerRateProbe(0.12 if args.case == "fault" else 0.0)
    try:
        while not stopping.is_set():
            rclpy.spin_once(node, timeout_sec=0.25)
    except (KeyboardInterrupt, rclpy.executors.ExternalShutdownException):
        pass
    finally:
        node.destroy_node()
        rclpy.try_shutdown()


if __name__ == "__main__":
    main()
