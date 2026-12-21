# TIME-004 · Message header timestamp outside its clock window

A monitored header has a zero stamp or is offset from the comparable observer clock by more than a configured threshold, which defaults to one second. The evidence records the samples and observed offsets.

Stamp the message from the publishing node's ROS clock and verify that the sender and receiver use the same time source.

Run `ros2 topic echo --once <topic>` to inspect the relevant ROS graph or timing details.

[ROS 2 reference](https://design.ros2.org/articles/clock_and_time.html)
