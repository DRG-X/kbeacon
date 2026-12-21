# GRAPH-001 · Subscriber has no publisher

A subscription stays visible without a publisher on its resolved topic for more than the configured interval, which defaults to 10 seconds. Configured command topics are reported as errors. The evidence includes observed duration and similar published names with a shared type.

Start the expected producer or correct the topic name, namespace or remapping.

Run `ros2 topic info --verbose <topic>` to inspect the relevant ROS graph or timing details.

[ROS 2 reference](https://docs.ros.org/en/jazzy/Concepts/Basic/About-Topics.html)
