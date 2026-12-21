"""Describe a standard talker with an explicit namespace and remap."""

from launch import LaunchDescription
from launch_ros.actions import Node as LaunchNode


def generate_launch_description():
    options = [{"use_sim_time": True}]
    talker = LaunchNode(
        package="demo_nodes_cpp",
        executable="talker",
        name="stream",
        namespace="/lab",
        remappings=[("chatter", "telemetry")],
        parameters=options,
    )
    return LaunchDescription([talker])
