"""Declare numeric ROS parameters by type without supplying a default."""

from rclpy.node import Node
from rclpy.parameter import Parameter as Param


class TypedProbe(Node):
    def __init__(self):
        super().__init__("typed_probe", namespace="/lab")
        self.declare_parameter("ticks", Param.Type.INTEGER)
        self.declare_parameters("", [("gain", Param.Type.DOUBLE)])
