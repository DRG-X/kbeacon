# Live source-to-runtime joins

Build the repository's Jazzy integration image and run the comparisons with both DDS implementations. The fixture builds its C++ packages once, then runs each middleware in a network-disabled container session.

```sh
make integration ROS_DISTRO=jazzy
ROSLENS_RULE_SUITE=runtime-diff bash fixtures/ws_m1_rules/run.sh jazzy \
  rmw_fastrtps_cpp rmw_cyclonedds_cpp
```

| Workspace | Expected comparison |
| --- | --- |
| `ws_runtime_diff/declared` | Exact matches in `/fleet` with an unrelated `/spare/sensor`. Injected drift adds a code-only declaration, a runtime-only node, and a topic-overlap rename. The expected mismatch fields are name, endpoint, reliability and message type. |
| `ws_param_batches`, `ws_param_names`, `ws_param_types`, `ws_timer_rate` | Exact anchors for `/lab/batch_probe`, `/lab/name_probe`, `/lab/parameter_probe` and `/lab/timer_rate_probe`. Including the independent batch harness introduces an ambiguous duplicate declaration. |
| `ws_concurrency` | Exact anchors for `/healthy_cases` at `healthy_callbacks/healthy_cases.py:16` and `/healthy_cpp` at `healthy_cpp/cases.cpp:15`, including healthy output endpoints. The two deliberately inactive fault examples are code-only. |
| `ws_launch_cmake` | The installed executable `available` matches `/cmake_launch_fixture` at `cmake_launch_fixture/src/main.cpp:8`. The package's separate broken launch remains the executable lookup negative control. |
| `ws_launch_params` | The installed healthy launch matches `/parameter_launch_fixture` at `parameter_launch_fixture/src/probe.cpp:8`. |
| `ws_healthy` | The upstream talker and listener are runtime-only and expose the expected publisher and subscription on `/chatter`. |
| `ws_launch_graph/launch_graph_probe`, `ws_launch_xml`, `ws_launch_yaml` | Each launch frontend records an anchored declaration and observes `/lab/stream` publishing `/lab/telemetry`. The talker's implementation belongs to the external `demo_nodes_cpp` package and is runtime-only. Exact local executable bindings and remapped endpoint diffs are also covered by the existing recorded launch cases. |
| `ws_qos_advisor` | The original reader and writer match `/lab/reader` at `reader.py:12` and `/writer` at `capture.py:50` in the original incompatible QoS fixture. |
| `ws_api_deprecation`, `ws_build_log`, `ws_dep_checks`, `ws_dep_sources`, `ws_launch_executables`, `ws_rosdep` | These source, metadata and executable fixtures declare no application nodes. Comparison against a real empty ROS graph returns no source or runtime difference. |

The CMake and launch-parameter probes run until interrupted only when the checker sets `ROSLENS_WORKSPACE_JOIN_FIXTURE`. The checker launches only the healthy applications in the concurrency workspace. The three original compiled fault workspaces use the separate M0 capture comparison. Metadata-only rule decisions use the saved fault cases. The generated managed, service and action packages use the separate scaffold comparison. [Additional workspace checks](verify_remaining.py) · [M0 fixture comparison](verify_m0.py) · [Recorded executable bindings](../ws_launch_graph/README.md) · [Scaffold fixture comparison](../scaffold_managed/verify_join.py)
