from launch import LaunchDescription
from launch.substitutions import LaunchConfiguration
from launch_ros import actions


def generate_launch_description():
    return LaunchDescription(
        [
            actions.Node(package="launch_executable_fixture", executable="installed"),
            actions.Node(
                package="launch_executable_fixture",
                executable=LaunchConfiguration("external_executable"),
            ),
            actions.Node(package="outside_workspace", executable="remote_node"),
        ]
    )
