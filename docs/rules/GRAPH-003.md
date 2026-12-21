# GRAPH-003 · Topic name has multiple message types

The observed graph assigns more than one message type to endpoints on the same resolved topic. The evidence lists the endpoint's node, direction and type.

Align the message types or route distinct message types onto separate topics.

Run `ros2 topic info --verbose <topic>` to inspect the relevant ROS graph or timing details.

[ROS 2 reference](https://docs.ros.org/en/jazzy/Concepts/Basic/About-Topics.html)
