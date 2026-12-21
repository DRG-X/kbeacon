import message_filters as filters
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from sensor_msgs.msg import LaserScan


class Subscriber:
    """An application-side listener that has no ROS endpoint."""


def synchronize():
    node = Node("synchronizer")
    left = filters.Subscriber(node, LaserScan, "/front/scan")
    right = filters.Subscriber(node, LaserScan, "/rear/scan")
    executor = MultiThreadedExecutor(num_threads=2)
    executor.add_node(node)
    return executor, left, right, Subscriber()
