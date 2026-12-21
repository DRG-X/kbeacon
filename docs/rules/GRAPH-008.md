# GRAPH-008 · Service client has no server

A service client remains visible for more than 10 seconds without a discovered server for the service name. The finding requires a continuously observed absence interval.

Start the intended service server or correct the resolved service name and remappings.

Run `ros2 service list --show-types` to inspect the relevant ROS graph or timing details.

[ROS 2 reference](https://docs.ros.org/en/jazzy/Concepts/Basic/About-Services.html)
