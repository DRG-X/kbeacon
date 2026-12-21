"""A subscriber whose review diff should preserve its durable 16-message queue."""

from rclpy.node import Node
from rclpy.qos import DurabilityPolicy, HistoryPolicy
from rclpy.qos import QoSProfile as Profile
from rclpy.qos import ReliabilityPolicy as Reliability
from std_msgs.msg import String


class Reader(Node):
    def __init__(self) -> None:
        super().__init__("reader", namespace="/lab")
        self.received: list[str] = []
        self.subscription = self.create_subscription(
            String,
            "state",
            self.read,
            Profile(
                depth=16,
                reliability=Reliability.RELIABLE,
                durability=DurabilityPolicy.TRANSIENT_LOCAL,
                history=HistoryPolicy.KEEP_LAST,
            ),
        )

    def read(self, message: String) -> None:
        self.received.append(message.data)
