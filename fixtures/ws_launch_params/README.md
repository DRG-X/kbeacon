# Launch parameter fixture

The package installs its `config/` and `launch/` directories. The healthy launch loads `healthy.yaml` and reports `pulse_ms=250`. The missing-file fault refers to `missing.yaml`. The stale-scope fault passes a readable YAML file whose section is keyed to `/lab/stale_probe`. Both faults leave the running node at its 100 ms default on Jazzy with Fast DDS and Cyclone DDS.

```sh
uv run --locked lens workspace diagnose fixtures/ws_launch_params
uv run --locked pytest -q packages/lens-workspace/tests/test_launch_parameters.py
```

The fixture built with C++ warnings treated as errors in a network-disabled Jazzy container using image `sha256:71d9f6d5068b539bf7bc5e74d87964fca8b7a6edf2a28d73af53e266ff66a324`. The CLI and VS Code report `DEP-008` at `parameter_launch_fixture/launch/fault.launch.py:14:13` and `DEP-010` at `parameter_launch_fixture/config/stale_scope.yaml:1:1`.

To reproduce with sourced ROS, build the fixture into a temporary overlay.

```sh
scratch=$(mktemp -d)
colcon --log-base "$scratch/log" build --base-paths fixtures/ws_launch_params \
  --packages-select parameter_launch_fixture --build-base "$scratch/build" \
  --install-base "$scratch/install"
source "$scratch/install/setup.bash"
ros2 launch parameter_launch_fixture healthy.launch.py
ros2 launch parameter_launch_fixture fault.launch.py
ros2 launch parameter_launch_fixture stale_scope.launch.py
```
