"""Launch the probe with a parameter file keyed to a previous node name."""

from launch import LaunchDescription
from launch.substitutions import PathJoinSubstitution
from launch_ros.actions import Node
from launch_ros.substitutions import FindPackageShare


def generate_launch_description():
    parameters = PathJoinSubstitution(
        [FindPackageShare("parameter_launch_fixture"), "config", "stale_scope.yaml"]
    )
    return LaunchDescription(
        [
            Node(
                package="parameter_launch_fixture",
                executable="probe",
                name="parameter_launch_fixture",
                namespace="/lab",
                parameters=[parameters],
            ),
        ]
    )
