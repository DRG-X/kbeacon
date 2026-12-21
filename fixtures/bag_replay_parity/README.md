# Paired bag and ROS graph replay

Replay evaluates timing, topic-rate and log observations derived from recorded messages. It can also reconstruct the TF graph from standard `/tf` and `/tf_static` messages. For endpoint QoS, node clock domains and graph observations, pass a companion file of RosLens v1 `Snapshot` objects, one JSON object per line.

```sh
uv run --locked lens bag replay recording.mcap --graph-capture graph.jsonl
```

The capture must describe the same session and use the bag log's UTC time base. Simulation-time bag stamps require prior clock alignment. Replay accepts one source and ROS environment per capture, with strictly increasing observation timestamps. The capture is limited to 8 MiB per snapshot line and 128 MiB total. Replay selects the latest observation at or before each tick. The observation expires after two seconds by default. Use `--graph-max-age-ns` to set a window from one nanosecond through 60 seconds.

Topic and time filters apply to bag messages. Companion findings retain the captured observation time, the observed source and DDS metadata, and their age at the replay tick. A fresh companion supplies its own TF graph. At other ticks the shared live collector reconstructs TF from standard bag messages within the selected window. Unsupported or truncated records are marked as incomplete evidence. Bag-only findings cite bag-derived windows. Transform ages remain unknown unless the user confirms the time bases match with `--use-log-time-as-clock`.

```sh
uv run --locked pytest -q packages/lens-bags/tests/test_replay_tf.py
```

The deterministic MCAP and SQLite fixtures verify static and dynamic frames, changing parents, explicit clock comparison, healthy controls and the transition from fresh companion data back to bag evidence. The selected range does not include static transforms recorded before its first timestamp.

The paired ROS fixture requires the existing `roslens-m0-jazzy:test` image from `make integration ROS_DISTRO=jazzy`.

```sh
bash fixtures/bag_replay_parity/run.sh
```

The fixture records serialized ROS `/replay_paired` and `/tf` messages alongside the actual observer in separate network-disabled Cyclone DDS scenarios. It encodes the received bytes in MCAP on the host and requires at least 95% of distinct live rule/entity signatures to recur during replay. QOS-001 and TF-004 must appear in the fault run and stay absent in the healthy control.

The latest verification reproduced all six live signatures across the two fixtures. Each capture contained 140 messages and five observer snapshots. The healthy replay matched both live findings. The fault replay matched its four live findings, including QOS-001 and TF-004, and emitted one additional informational PERF-004 finding on the recorded stream. Bag-only replay identified the TF conflict without an endpoint QoS finding.
