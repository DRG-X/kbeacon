"""Minimal node for validating exact YAML parameter overrides."""

from rclpy.node import Node


class NameProbe(Node):
    def __init__(self):
        super().__init__("name_probe", namespace="/lab")
        self.declare_parameter("pulse_count", 2)
