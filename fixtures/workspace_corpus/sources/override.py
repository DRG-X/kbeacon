from rclpy.node import Node
from std_msgs.msg import String


class Override(Node):
    def __init__(self):
        super().__init__("override")
        self.declare_parameter("output_topic", "/overrides")
        configured = self.get_parameter("output_topic")
        self.create_publisher(String, configured.value, 10)
