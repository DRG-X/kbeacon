from launch import LaunchDescription
from launch_ros.actions import Node


def generate_launch_description():
    return LaunchDescription(
        [
            Node(package="cmake_launch_fixture", executable="available"),
            Node(package="cmake_launch_fixture", executable="smoke"),
            Node(package="cmake_launch_fixture", executable="missing"),
        ]
    )
