# GRAPH-004 · Potential topic name or namespace mismatch

Two topic names with a shared message type differ only by a small edit, namespace or prefix, and at least one side lacks an endpoint in the opposite direction. The match is a heuristic and may be intentional.

ROS action feedback and status are protocol endpoints. RosLens evaluates action client and server correspondence separately with GRAPH-009. [ROS 2 action namespacing](https://design.ros2.org/articles/actions.html#namespacing)

Compare the endpoints' intended routes and correct the namespace, spelling or remapping if they should connect.

Run `ros2 topic list --show-types` to inspect the relevant ROS graph or timing details.

[ROS 2 reference](https://design.ros2.org/articles/topic_and_service_names.html)
