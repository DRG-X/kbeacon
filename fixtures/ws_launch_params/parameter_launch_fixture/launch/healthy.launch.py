"""Launch the probe with an installed parameter file."""

from launch import LaunchDescription
from launch.substitutions import PathJoinSubstitution
from launch_ros.actions import Node
from launch_ros.substitutions import FindPackageShare


def generate_launch_description():
    parameters = PathJoinSubstitution(
        [
            FindPackageShare("parameter_launch_fixture"),
            "config",
            "healthy.yaml",
        ]
    )
    return LaunchDescription(
        [
            Node(
                package="parameter_launch_fixture",
                executable="probe",
                name="parameter_launch_fixture",
                namespace="/",
                parameters=[parameters],
            ),
        ]
    )
