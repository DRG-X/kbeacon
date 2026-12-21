# PERF-001 · Topic rate is below its reference

The observed average rate lies more than 30 percent below a configured expected rate or supplied learned baseline. The reference and observed statistics window are included in the evidence.

Use an earlier known-good capture to set a fixed reference for Doctor or the dashboard.

```sh
lens doctor --snapshot current.json --rate-baseline known-good.json --fail-on warning
lens server --rate-baseline known-good.json
```

The reference needs a periodic topic with one observed publisher, at least five messages in a window of five seconds or more, and inter-arrival variation of at most 0.10. Current evidence must cover at least the same window and match the source, ROS distribution, middleware, topic and publisher identity. `lens doctor --live --rate-baseline PATH` also accepts the reference. Match `--source` to the source ID in the reference file.

The known-good Jazzy timer captures supplied references of 20.0 Hz on Fast DDS and 20.3 Hz on Cyclone DDS. The paired fault captures reported 8.4 Hz and 8.3 Hz respectively. Both self-comparison controls stayed clear. Chromium displayed the actual Fast DDS reference and fault measurements. [Timer fixture](PERF-003.md)

Compare publisher frequency under load, then check executor capacity and QoS.

Run `ros2 topic hz <topic>` to inspect the relevant ROS graph or timing details.

[ROS 2 reference](https://docs.ros.org/en/jazzy/Concepts/Intermediate/About-Topic-Statistics.html)
