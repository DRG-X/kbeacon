# TIME-002 · Simulation time has no clock publisher

An observed node has use_sim_time enabled and the graph reports no `rosgraph_msgs/msg/Clock` publisher on `/clock`. This finding requires known clock topic state. If publishers use a different message type on `/clock`, the finding lists the observed types.

Start the simulator or clock bridge when using simulated time, or configure system time when it is intended.

Run `ros2 topic info --verbose /clock` to inspect the relevant ROS graph or timing details.

[ROS 2 reference](https://design.ros2.org/articles/clock_and_time.html)
