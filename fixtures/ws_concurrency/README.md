# Workspace callback diagnostics

The Python and C++ fault packages each contain examples for CONC-001 through CONC-005. The healthy controls use asynchronous requests, initialize resources outside callbacks and protect mutable state with locks. Run the analyzer on source. Running the intentionally blocking nodes is unnecessary.

```sh
uv run --locked lens workspace diagnose fixtures/ws_concurrency
uv run --locked pytest packages/lens-workspace/tests/test_concurrency.py
```

The CLI lists twelve source-anchored findings across the two fault packages and zero in the healthy packages. Python covers separate service polling and nested spin sites and two blocking operations. C++ covers a ROS service future, service polling, sleep, unsynchronized state and publisher creation. Editor diagnostics preserve severity and source anchors and offer no dependency fix for a concurrency finding.

The two C++ fixtures built with `-Wall -Wextra -Wpedantic -Werror` in a network-disabled Jazzy container. Reproduce with `bash fixtures/ws_concurrency/build_cpp.sh` after building the local `roslens-m0-jazzy:test` image. Both builds finished in 45.1 seconds on the development runner.

The detector resolves direct class bindings in one source file. Python supports direct rclpy node subclasses and bound methods or literal lambdas. C++ supports direct rclcpp node subclasses with inline callback definitions, literal lambdas or `std::bind`. Dynamic registration, cross-file callback implementations, arbitrary call chains and build-dependent overloads require review outside this fixture.

The checks use the installed parsers and no ROS or third-party source execution. The upstream rclpy service client documents the synchronous callback hazard, and the ROS guide documents default and explicit callback groups. [rclpy service client](https://github.com/ros2/rclpy/blob/f4737a084c8ea4143cf0fdfe6565f327dae940d0/rclpy/rclpy/client.py) · [ROS callback groups guide](https://github.com/ros2/ros2_documentation/blob/915f9f5f8d28c98fe42d1e960ee5421f8c1a7bd2/source/ROS-Framework/nodes/Working-with-nodes/Using-callback-groups.rst)
