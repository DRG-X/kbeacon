# PERF-003 · Publisher rate below its declared timer cadence

Compare a workspace with a captured ROS snapshot to check the observed rate of a publisher linked to a literal Python timer.

```sh
uv run --locked lens workspace compare PATH --snapshot capture.json
```

The rule requires a unique source node match and a single observed publisher with the same topic and message type. It uses a system-clock node, at least five observed messages and a measurement window spanning at least five seconds and five timer periods. The default rate limit is 80% of the declared cadence. The finding cites the timer's source location and the measured window.

The isolated Jazzy fixture declares a 50 ms timer and delays the callback by 120 ms in the fault case. Each recorded comparison used a ten-second window.

| Middleware | Healthy rate | Fault rate | Fault source |
| --- | ---: | ---: | --- |
| Fast DDS | 20.0 Hz | 8.4 Hz | `timer_rate_probe/speaker.py:20:23` |
| Cyclone DDS | 20.3 Hz | 8.3 Hz | `timer_rate_probe/speaker.py:20:23` |

Both healthy captures produced zero `PERF-003` findings. Chromium displayed the finding and its source location when the workspace page loaded the Fast DDS fault capture. The runner uses the cached Jazzy fixture image and an isolated network.

```sh
scratch=$(mktemp -d)
UV_OFFLINE=1 bash fixtures/ws_timer_rate/run.sh "$scratch"
```

The observed rate can also reflect transport loss, scheduling or a different deployed revision. Compare callback and executor timing with the observed rate. Dynamic registration, complex publication paths and C++ callback attribution require more source evidence. [rclpy timer API](https://github.com/ros2/rclpy/blob/f4737a084c8ea4143cf0fdfe6565f327dae940d0/rclpy/rclpy/node.py#L1750) · [Fixture](../../fixtures/ws_timer_rate/)
