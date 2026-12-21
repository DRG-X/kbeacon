# TIME-003 · Observed simulation clock moved backwards

The observer received a `/clock` sample earlier than the preceding sample. The finding shows both timestamps and their signed difference as exact decimal nanoseconds. The live rule reports a recent jump while the clock topic remains visible.

Review simulator resets, repeated playback and clock publishers. The observation identifies the change in the received clock stream. [ROS clock and time design](https://design.ros2.org/articles/clock_and_time.html)

The isolated Jazzy fixture verified two seconds of backward movement with both Fast DDS and Cyclone DDS. Forward samples produced no jump observation.

```sh
ROSLENS_RULE_SUITE=clock-jump bash fixtures/ws_m1_rules/run.sh jazzy \
  rmw_fastrtps_cpp rmw_cyclonedds_cpp
```
