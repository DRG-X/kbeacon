"""Declare numeric parameters without publishing application data."""

import rclpy
from rclpy.node import Node as RosNode


class ParameterProbe(RosNode):
    def __init__(self):
        super().__init__("parameter_probe", namespace="/lab")
        self.declare_parameter("pulse_count", -2)
        self.period = self.declare_parameter(name="period_s", value=0.5).value


def main():
    rclpy.init()
    try:
        node = ParameterProbe()
        node.destroy_node()
    finally:
        rclpy.shutdown()
