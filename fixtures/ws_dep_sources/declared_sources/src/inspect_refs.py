import sys

import requests
import tf2_ros
from rclpy.node import Node
from source_interfaces.msg import SequenceTag

try:
    from std_srvs.srv import Trigger
except ImportError:
    Trigger = None


def references():
    return (sys.version, requests.__name__, tf2_ros.__name__, Node, SequenceTag)
