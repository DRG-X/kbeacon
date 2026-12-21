from rclpy.node import Node as RosNode
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import Image

STREAM = "/front/image"


class Camera(RosNode):
    def __init__(self):
        super().__init__("front_camera")
        self.output = self.create_publisher(Image, STREAM, qos_profile_sensor_data)
        self.create_timer(0.05, self.capture)

    def capture(self):
        self.output.publish(Image())
