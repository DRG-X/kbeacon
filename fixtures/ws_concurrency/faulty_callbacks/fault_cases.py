"""Static fault examples. Run the workspace diagnostic instead of starting this node."""

from pathlib import Path
from time import sleep as pause

import rclpy as ros
from rclpy.callback_groups import MutuallyExclusiveCallbackGroup, ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor as Threads
from rclpy.node import Node
from std_msgs.msg import String
from std_srvs.srv import Trigger


class FaultCases(Node):
    def __init__(self):
        super().__init__("fault_cases")
        self.count = 0
        self.calls = MutuallyExclusiveCallbackGroup()
        self.readers = ReentrantCallbackGroup()
        self.client = self.create_client(Trigger, "trigger", callback_group=self.calls)
        self.timer = self.create_timer(0.1, self.tick, self.calls)
        self.sub = self.create_subscription(
            String, "input", self.read_count, 10, callback_group=self.readers
        )

    def tick(self):
        self.count += 1
        while not self.client.wait_for_service(timeout_sec=0.1):
            pause(0.1)
        self.client.call(Trigger.Request())
        ros.spin_once(self)
        self.get_logger().info(Path("counter.txt").read_text())
        self.create_publisher(String, "ephemeral", 10)

    def read_count(self, _message):
        self.get_logger().info(str(self.count))


def main():
    ros.init()
    node = FaultCases()
    runner = Threads(num_threads=2)
    runner.add_node(node)
    runner.spin()
