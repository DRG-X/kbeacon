from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy
from std_msgs.msg import String


class Sensor(Node):
    def __init__(self):
        super().__init__("sensor", namespace="/fleet")
        self.create_publisher(
            String,
            "state",
            QoSProfile(depth=10, reliability=ReliabilityPolicy.RELIABLE),
        )
        self.create_publisher(String, "status", 10)
        self.create_publisher(String, "optional", 10)


def make_signal():
    signal = Node("signal", namespace="/fleet")
    signal.create_publisher(String, "position", 10)
    signal.create_publisher(String, "velocity", 10)
    return signal


class Standby(Node):
    def __init__(self):
        super().__init__("standby", namespace="/fleet")
