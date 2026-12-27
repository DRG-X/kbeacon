"""Run against a real ROS graph inside the disposable integration container."""

import os
import time

import rclpy
from lens_agent.observer import ObserverNode
from rclpy.action import graph as action_graph
from rclpy.context import Context
from rclpy.qos import qos_profile_sensor_data
from rclpy.utilities import get_rmw_implementation_identifier
from tf2_msgs.msg import TFMessage


def main() -> None:
    context = Context()
    rclpy.init(args=[], context=context)
    try:
        observer = ObserverNode(context)
        try:
            assert observer.get_fully_qualified_name() == "/_lens_agent"
            assert list(observer.publishers) == []
            assert list(observer.services) == []
            name, namespace = observer.get_name(), observer.get_namespace()
            assert observer.get_service_names_and_types_by_node(name, namespace) == []
            assert observer.get_publishers_info_by_topic("/parameter_events") == []
            assert observer.get_subscriptions_info_by_topic("/tf") == []
            subscription = observer.create_subscription(
                TFMessage, "/tf", lambda message: None, qos_profile_sensor_data
            )
            # In Cyclone DDS the local subscription can take another graph update.
            deadline = time.monotonic() + 2
            while not (endpoints := observer.get_subscriptions_info_by_topic("/tf")):
                if time.monotonic() >= deadline:
                    raise RuntimeError("The observer's /tf subscription did not appear")
                time.sleep(0.02)
            [endpoint] = endpoints
            assert endpoint.node_name == "_lens_agent"
            assert endpoint.node_namespace == "/"
            assert endpoint.topic_type == "tf2_msgs/msg/TFMessage"
            assert bytes(endpoint.endpoint_gid)
            assert (
                endpoint.qos_profile.reliability == qos_profile_sensor_data.reliability
            )
            assert action_graph.get_action_names_and_types(observer) == []
            assert context.get_domain_id() == int(os.environ["ROS_DOMAIN_ID"])
            assert (
                get_rmw_implementation_identifier() == os.environ["RMW_IMPLEMENTATION"]
            )
            assert observer.destroy_subscription(subscription)
        finally:
            observer.destroy_node()
    finally:
        context.try_shutdown()
    print("Passive observer and installed rclpy graph APIs passed the spike")


if __name__ == "__main__":
    main()
