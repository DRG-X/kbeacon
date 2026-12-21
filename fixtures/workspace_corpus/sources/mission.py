from example_interfaces.action import Fibonacci
from rclpy.action import ActionClient, ActionServer
from rclpy.node import Node


class Mission(Node):
    def __init__(self):
        super().__init__("mission")
        self.upstream = ActionClient(self, Fibonacci, "/number_source")
        self.server = ActionServer(self, Fibonacci, "/mission", self.complete)

    def complete(self, handle):
        result = Fibonacci.Result()
        handle.succeed()
        return result
