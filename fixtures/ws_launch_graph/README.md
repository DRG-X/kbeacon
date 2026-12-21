# Static launch graph fixture

```sh
uv run --locked lens workspace launch-graph fixtures/ws_launch_graph
uv run --locked lens workspace launch-graph fixtures/ws_launch_xml
uv run --locked lens workspace launch-graph fixtures/ws_launch_yaml
```

The report lists node actions returned in a literal Python `LaunchDescription` and direct `node` actions in XML and YAML launch files. It records source locations, explicit names, namespaces, remappings and inline parameter declarations. Single-assignment Python names can refer to the action list, actions or fields. Boolean and finite numeric parameters carry their values where applicable. String and array values stay in the source, as do values with credential-like keys.

An explicit absolute namespace and literal node name can provide a fully qualified name. Conditional actions retain the condition flag. Launch substitutions, includes, group-scoped nodes, argument-based remaps and dynamically assembled descriptions appear with unresolved fields or file issues when they need additional evaluation. XML declarations that define entities and YAML aliases remain outside the supported inputs.

The isolated Jazzy fixture starts the standard demo talker from `talker.launch.py`. Fast DDS and Cyclone DDS both reported `/lab/stream` as a publisher on `/lab/telemetry` and read `use_sim_time=true` from the node's parameter service. The raw remapping, `chatter` to `telemetry`, matches the names resolved under `/lab`. [ROS Node launch action](https://github.com/ros2/launch_ros/blob/97b758478d8bf343a1e83ab419210d790da53d80/launch_ros/launch_ros/actions/node.py)

The XML and YAML fixtures passed the same live checks on both Jazzy middleware implementations. Use `verify.py` inside the network-disabled Jazzy fixture container and pass the absolute path to the mounted XML or YAML file. The extracted actions are anchored at line 2, column 3 for XML and line 2, column 5 for YAML. [XML source](../ws_launch_xml/launch/talker.launch.xml) · [YAML source](../ws_launch_yaml/launch/talker.launch.yaml)

The launch comparison tests generate a Python console-script package and a CMake package whose `sensor_reader` executable comes from `src/driver.cpp`. XML and YAML files launch the nodes as `/lab/stream` and remap `~/status` to `/lab/telemetry`. The recorded Fast DDS and Cyclone DDS snapshots came from isolated Jazzy builds of both packages. The saved JSON omits host telemetry. Replay checks exact source and endpoint mapping, a known QoS-depth mismatch, an ambiguous launch identity and dynamic CMake metadata. [Recorded captures](recorded_join/) · [Replay tests](../../packages/lens-workspace/tests/test_runtime_diff.py)
