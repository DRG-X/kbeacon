# PERF-004 · Topic dominates observed traffic

The observed topic exceeds a configured absolute bandwidth limit or consumes more than 30 percent of traffic in a comparable window with multiple active topics. The observation describes traffic received by RosLens.

Measure the payload and frequency requirements. Consider reducing data, compressing or using in-process composition when appropriate.

Run `ros2 topic bw <topic>` to inspect the relevant ROS graph or timing details.

[ROS 2 reference](https://docs.ros.org/en/jazzy/Concepts/Intermediate/About-Topic-Statistics.html)
