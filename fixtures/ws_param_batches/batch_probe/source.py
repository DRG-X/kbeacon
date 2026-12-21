"""Declare parameter overrides with the standard rclpy batch API."""

from rclpy.node import Node


class BatchProbe(Node):
    def __init__(self) -> None:
        super().__init__("batch_probe", namespace="/lab")
        self.declare_parameters(
            namespace="timing",
            parameters=[
                ("pulse_count", -2),
                ("period_s", 0.5),
                ("enabled", True),
                ("mode", "automatic"),
            ],
        )
        self.declare_parameters("", [("warmup_s", 1.5)])
