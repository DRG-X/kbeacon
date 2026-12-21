# CONC-005 · ROS resource created in a callback

A registered callback creates a ROS publisher, subscription or timer on its owning node. Repeated invocations can repeatedly allocate resources and recreate DDS endpoints. [rclcpp Node resource APIs](https://github.com/ros2/rclcpp/blob/a40ddea4f38672f1e2c27cf8b497f2d80754f3dd/rclcpp/include/rclcpp/node.hpp) · [ROS callback groups](https://github.com/ros2/ros2_documentation/blob/915f9f5f8d28c98fe42d1e960ee5421f8c1a7bd2/source/ROS-Framework/nodes/Working-with-nodes/Using-callback-groups.rst)

Check the expected lifetime and whether this registration can execute more than once. Create long-lived resources in the constructor or an appropriate lifecycle transition and reuse them.

The check anchors the direct creation call. It does not infer how often a branch runs or whether resources are later destroyed.

Run `lens workspace diagnose fixtures/ws_concurrency` to reproduce the source anchors. [Fault and healthy controls](../../fixtures/ws_concurrency/)
