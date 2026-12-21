# GRAPH-006 · Competing command topic publishers

A configured command topic has multiple publisher endpoints without an identified configured multiplexer on its route. The finding records publisher names and recognized multiplexer names.

Review the command routes and funnel competing producers through a multiplexer or select one source.

Run `ros2 topic info --verbose <topic>` to inspect the relevant ROS graph or timing details.

[ROS 2 reference](https://docs.ros.org/en/jazzy/Concepts/Basic/About-Topics.html)
