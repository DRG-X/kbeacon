# PERF-002 · Periodic topic has excessive inter-arrival jitter

A topic known to be periodic has a measured coefficient of variation above 0.3 by default. This rule needs enough messages to estimate more than one inter-arrival interval.

Measure callback schedules and execution time. Move interfering work away from the publisher's timing path where appropriate.

Run `ros2 topic hz <topic>` to inspect the relevant ROS graph or timing details.

[ROS 2 reference](https://docs.ros.org/en/jazzy/Concepts/Intermediate/About-Executors.html)
