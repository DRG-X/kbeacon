# CONC-001 · Synchronous service wait in a callback

A registered callback calls a proven rclpy service client synchronously or waits on an rclcpp service future. The check requires a shared mutually exclusive callback group or an explicitly resolved single-threaded executor. [ROS synchronous and asynchronous service calls](https://github.com/ros2/ros2_documentation/blob/915f9f5f8d28c98fe42d1e960ee5421f8c1a7bd2/source/ROS-Framework/interfaces/services/Working-with-services/Sync-Vs-Async.rst) · [ROS callback groups](https://github.com/ros2/ros2_documentation/blob/915f9f5f8d28c98fe42d1e960ee5421f8c1a7bd2/source/ROS-Framework/nodes/Working-with-nodes/Using-callback-groups.rst)

Review the reported client, callback registration and executor binding. Use call_async() or async_send_request() and handle completion in a separate callback.

Python recognizes a client field assigned in the node constructor. C++ recognizes a direct service-request future and a local future initialized from that request. Unknown client ownership and dynamic executor configuration can leave gaps.

Run `lens workspace diagnose fixtures/ws_concurrency` to reproduce the source anchors. [Fault and healthy controls](../../fixtures/ws_concurrency/)
