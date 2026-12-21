"""Launch the probe while referencing a missing parameter file."""

from launch import LaunchDescription
from launch.substitutions import PathJoinSubstitution
from launch_ros.actions import Node
from launch_ros.substitutions import FindPackageShare


def generate_launch_description():
    parameters = PathJoinSubstitution(
        [
            FindPackageShare("parameter_launch_fixture"),
            "config",
            "missing.yaml",
        ]
    )
    return LaunchDescription(
        [
            Node(
                package="parameter_launch_fixture",
                executable="probe",
                parameters=[parameters],
            ),
        ]
    )
