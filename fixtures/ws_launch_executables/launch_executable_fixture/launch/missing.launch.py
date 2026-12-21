from launch import LaunchDescription
from launch_ros.actions import Node as LaunchNode


def generate_launch_description():
    return LaunchDescription(
        [
            LaunchNode(
                package="launch_executable_fixture",
                executable="missing_entry",
            ),
        ]
    )
