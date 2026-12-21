"""A graph observer with no ROS publishers or services."""

from rcl_interfaces.msg import ParameterEvent
from rclpy.context import Context
from rclpy.node import Node
from rclpy.parameter import Parameter


class _DiscardedParameterEvents:
    def publish(self, _event: ParameterEvent) -> None:
        """Keep the observer's local parameter changes out of the ROS graph."""


class ObserverNode(Node):
    def __init__(self, context: Context) -> None:
        super().__init__(
            "_lens_agent",
            context=context,
            use_global_arguments=False,
            enable_rosout=False,
            start_parameter_services=False,
            parameter_overrides=[
                Parameter("start_type_description_service", value=False)
            ],
        )

    def create_publisher(self, msg_type, topic, *args, **kwargs):
        # rclpy initializes this built-in publisher even with parameter services disabled.
        if msg_type is ParameterEvent and topic == "/parameter_events":
            return _DiscardedParameterEvents()
        raise RuntimeError("The RosLens observer cannot create ROS publishers")

    def create_service(self, *args, **kwargs):
        raise RuntimeError("The RosLens observer cannot create ROS services")
