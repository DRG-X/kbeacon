from rclpy import create_node
from rclpy.callback_groups import MutuallyExclusiveCallbackGroup
from std_srvs.srv import Trigger


def start(route):
    node = create_node("recovery")
    group = MutuallyExclusiveCallbackGroup()
    node.create_client(Trigger, route, callback_group=group)
    node.create_service(Trigger, "/recover", complete, callback_group=group)
    return node


def complete(request, response):
    response.success = request is not None
    return response
