from geometry_msgs.msg import Twist
from rclpy.lifecycle import LifecycleNode
from rclpy.qos import DurabilityPolicy, QoSProfile


class WheelControl(LifecycleNode):
    INPUT = "cmd_vel"

    def __init__(self):
        super().__init__(node_name="wheel_control")
        self.create_subscription(
            msg_type=Twist,
            topic=f"/base/{self.INPUT}",
            callback=self.on_command,
            qos_profile=QoSProfile(depth=4, durability=DurabilityPolicy.VOLATILE),
        )
        self.declare_parameter("wheel_radius", 0.08)

    def on_command(self, message):
        self.last_command = message
