from rclpy.node import Node
from rclpy.time import Time
from tf2_ros import Buffer, TransformListener


def locate():
    node = Node("localization")
    buffer = Buffer()
    listener = TransformListener(buffer, node)
    transform = buffer.lookup_transform("map", "base_link", Time())
    return listener, transform
