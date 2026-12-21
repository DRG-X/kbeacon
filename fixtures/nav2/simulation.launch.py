"""Start the Nav2 simulation with a consistent clock for its launch adapter."""

from pathlib import Path

from ament_index_python.packages import get_package_share_directory
from launch import LaunchDescription
from launch.actions import (
    DeclareLaunchArgument,
    IncludeLaunchDescription,
    OpaqueFunction,
)
from launch.conditions import IfCondition
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node, SetRemap
from launch_ros.ros_adapters import get_ros_node
from rclpy.parameter import Parameter


def use_simulated_launch_clock(context):
    """Set the clock for the helper node created by launch_ros itself."""
    launch_node = get_ros_node(context)
    result = launch_node.set_parameters_atomically(
        [Parameter("use_sim_time", value=True)]
    )
    if not result.successful:
        raise RuntimeError(
            f"Could not set the Nav2 launch adapter clock: {result.reason}"
        )


def generate_launch_description():
    """Include the installed TurtleBot3 simulation with explicit launch arguments."""
    original = (
        Path(get_package_share_directory("nav2_bringup"))
        / "launch"
        / "tb3_simulation_launch.py"
    )
    stock_model = (
        Path(get_package_share_directory("nav2_minimal_tb3_sim"))
        / "urdf"
        / "gz_waffle.sdf.xacro"
    )
    forwarded = ("x_pose", "y_pose", "params_file")
    route_velocity = LaunchConfiguration("velocity_mux")
    return LaunchDescription(
        [
            *(DeclareLaunchArgument(name) for name in forwarded),
            DeclareLaunchArgument("robot_sdf", default_value=str(stock_model)),
            DeclareLaunchArgument(
                "map",
                default_value=str(original.parent.parent / "maps" / "tb3_sandbox.yaml"),
            ),
            DeclareLaunchArgument("velocity_mux", default_value="false"),
            DeclareLaunchArgument("autostart", default_value="true"),
            OpaqueFunction(function=use_simulated_launch_clock),
            # Composed Nav2 nodes receive these rules before their local remaps.
            *(
                SetRemap(
                    src=f"{node}:cmd_vel",
                    dst=topic,
                    condition=IfCondition(route_velocity),
                )
                for node, topic in (
                    ("controller_server", "/cmd_vel_controller"),
                    ("behavior_server", "/cmd_vel_recovery"),
                    ("docking_server", "/cmd_vel_dock"),
                )
            ),
            Node(
                package="twist_mux",
                executable="twist_mux",
                name="twist_mux",
                output="screen",
                parameters=[LaunchConfiguration("params_file")],
                remappings=[("cmd_vel_out", "/cmd_vel_nav")],
                condition=IfCondition(route_velocity),
            ),
            IncludeLaunchDescription(
                PythonLaunchDescriptionSource(str(original)),
                launch_arguments={
                    "headless": "True",
                    "use_rviz": "false",
                    "use_sim_time": "true",
                    "map": LaunchConfiguration("map"),
                    "robot_sdf": LaunchConfiguration("robot_sdf"),
                    "autostart": LaunchConfiguration("autostart"),
                    **{name: LaunchConfiguration(name) for name in forwarded},
                }.items(),
            ),
        ]
    )
