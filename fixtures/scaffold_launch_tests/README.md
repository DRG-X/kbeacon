# Launch test scaffold verification

The `launch_test` scaffold adds `test/test_<node>_launch.py` to a ROS 2 package. It launches the package's installed executable with the selected ROS node name and namespace. The active test waits for the process to start and observes the node on the ROS graph through a separate `rclpy` context. The post-shutdown test requires a successful exit from the launched process. Pytest uses ROS launch testing's isolated-domain runner.

For an existing package, declare test dependencies on `launch_testing`, `launch_testing_ros`, `python3-pytest`, and `rclpy` where needed. Source ROS and the built workspace, then run the generated test directly. Ament Python packages with pytest enabled also run files in `test/` through `colcon test`.

```sh
source install/setup.bash
python3 -m pytest src/my_package/test/test_my_node_launch.py
```

The verifier digest-applies original Python and C++ node packages and the two generated test fragments in a scratch workspace. It checks source parsing and available DEP and CONC rules, then uses a local ROS image with its network disabled. The fixture runs Ruff, the ROS Python and C++ linters, colcon build and test, and direct pytest for the C++ package. A separate control requires launch testing to report an absent executable. [Runner](run.sh)

```sh
bash fixtures/scaffold_launch_tests/run.sh jazzy
```

Humble, Jazzy and Lyrical each built both packages and passed three colcon tests and the direct C++ launch test. The missing-executable control reported `executable 'absent' not found` on all three distributions.

The template uses the public process and exit assertions from `launch_testing` and the pytest domain isolation from `launch_testing_ros`. [Launch testing 3.4.13](https://github.com/ros2/launch/tree/3.4.13/launch_testing) · [ROS launch testing 0.26.13](https://github.com/ros2/launch_ros/tree/0.26.13/launch_testing_ros)
