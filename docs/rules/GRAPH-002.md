# GRAPH-002 · Publisher has no subscriber

A publisher stays visible without a subscriber for more than the configured 30-second interval. Fire-and-forget topics are exempt. This finding can be expected for optional data products.

Check whether another node should consume the topic. Remove the publisher if it was only for debugging.

Run `ros2 topic info --verbose <topic>` to inspect the relevant ROS graph or timing details.

[ROS 2 reference](https://docs.ros.org/en/jazzy/Concepts/Basic/About-Topics.html)

A publisher's action status or feedback is optional when the exact node, protocol topic and message type match an observed action server. A custom topic name that resembles the protocol remains eligible for the ordinary observation window. [Nav2 audit](../FALSE_POSITIVES.md) · [ROS 2 action protocol](https://github.com/ros2/design/blob/93a415bf928751d37fce6f83215c521658e20c93/articles/actions.md#goal-status-topic)
