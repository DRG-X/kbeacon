# TIME-001 · Nodes use mixed clock settings

Observed parameter values show use_sim_time enabled on at least one node and disabled on another. Nodes with unknown or contradictory settings are excluded from the evidence.

Use consistent clock settings across nodes exchanging stamped data.

Run `ros2 param get <node> use_sim_time` to inspect the relevant ROS graph or timing details.

[ROS 2 reference](https://design.ros2.org/articles/clock_and_time.html)
