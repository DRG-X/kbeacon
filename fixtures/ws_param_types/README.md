# ROS parameter type fixture

`ParameterProbe` declares an integer `pulse_count` and a double `period_s` in `/lab/parameter_probe`. The fault file supplies a double for `pulse_count`. The healthy file supplies an integer. The node exits after checking the overrides and publishes no application data.

```sh
uv run --locked lens workspace diagnose fixtures/ws_param_types
uv run --locked pytest -q packages/lens-workspace/tests/test_parameter_types.py
```

The optional runtime check uses a sourced ROS distribution in an isolated workspace.

```sh
scratch=$(mktemp -d)
colcon --log-base "$scratch/log" build --base-paths fixtures/ws_param_types \
  --packages-select parameter_probe --build-base "$scratch/build" --install-base "$scratch/install"
source "$scratch/install/setup.bash"
ros2 run parameter_probe parameter_probe --ros-args \
  --params-file fixtures/ws_param_types/parameter_probe/config/healthy.yaml
```

The fixture built and ran in network-disabled Humble, Jazzy and Lyrical containers. Each distribution accepted `healthy.yaml` and rejected `fault.yaml` with `InvalidParameterTypeException` on the `pulse_count` override (DOUBLE supplied, INTEGER expected). The CLI reported the corresponding exact YAML source anchor. [Diagnostic scope](../../docs/rules/DEP-011.md)
