"""Healthy source controls for read-only workspace diagnostics."""

from threading import Lock
from time import sleep

import rclpy
from rclpy.callback_groups import MutuallyExclusiveCallbackGroup, ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from std_msgs.msg import String
from std_srvs.srv import Trigger


class HealthyCases(Node):
    def __init__(self):
        super().__init__("healthy_cases")
        self.count = 0
        self.lock = Lock()
        self.calls = MutuallyExclusiveCallbackGroup()
        self.readers = ReentrantCallbackGroup()
        self.client = self.create_client(Trigger, "trigger", callback_group=self.calls)
        self.timer = self.create_timer(0.1, self.tick, callback_group=self.calls)
        self.sub = self.create_subscription(
            String, "input", self.read_count, 10, callback_group=self.readers
        )
        self.pub = self.create_publisher(String, "output", 10)

    def tick(self):
        with self.lock:
            self.count += 1
        if self.client.service_is_ready():
            future = self.client.call_async(Trigger.Request())
            future.add_done_callback(self.report)

    def report(self, future):
        self.get_logger().info(str(future.result()))

    def read_count(self, _message):
        with self.lock:
            data = str(self.count)
        self.pub.publish(String(data=data))

    def unregistered_helper(self):
        sleep(0.01)


def main():
    rclpy.init()
    node = HealthyCases()
    executor = MultiThreadedExecutor(num_threads=2)
    executor.add_node(node)
    try:
        executor.spin()
    finally:
        executor.shutdown()
        node.destroy_node()
        rclpy.try_shutdown()
