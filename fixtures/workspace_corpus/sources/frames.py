from geometry_msgs.msg import TransformStamped
from rclpy import create_node
from tf2_ros import StaticTransformBroadcaster, TransformBroadcaster


def send_frames():
    node = create_node("frames")
    broadcast = TransformBroadcaster(node)
    fixed = StaticTransformBroadcaster(node)
    transform = TransformStamped()
    transform.header.frame_id = "base_link"
    transform.child_frame_id = "lidar"
    transform.transform.rotation.w = 1.0
    fixed.sendTransform(transform)
    return node, broadcast, fixed
