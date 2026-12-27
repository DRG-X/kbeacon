# Nav2 navigation smoke mission

Run the network-isolated TurtleBot3 simulation with a real navigation goal.

```sh
bash docker/test-nav2.sh --autonomous-fixture --navigation-smoke --check-resources --include-snapshot
```

`--navigation-smoke` works with either fixture profile. It supplies the initial pose through `/initialpose` and waits for AMCL to localize at the configured spawn. It then publishes a single `/goal_pose` and checks the goal UUID on the NavigateToPose action status stream. The action must succeed and observed odometry must show at least 0.30 m of motion. The mission node stays alive while the verifier runs its existing warm-up and measurement. The JSON includes the verified mission outcome and timestamps.

The map-frame goal `(-1.35, -0.5)` is 0.65 m forward from the configured spawn `(-2.0, -0.5)`. RosLens verifies the installed YAML and PGM digests before launch. In the reviewed 1.3.14 map, the route's nearest non-free cell center is 0.414 m away. Taking half a cell's diagonal into account leaves at least 0.378 m of clearance, above the configured 0.22 m robot radius. [Pinned map](https://github.com/ros-navigation/navigation2/tree/58e4019eb149ed4387938d9cd13f38659b86f754/nav2_bringup/maps) · [Goal callback](https://github.com/ros-navigation/navigation2/blob/58e4019eb149ed4387938d9cd13f38659b86f754/nav2_bt_navigator/src/navigators/navigate_to_pose.cpp#L268-L274)

The first hosted mission succeeded and moved 0.413 m by odometry. It recorded eight warnings after the existing warm-up. Supply `--amcl-transform-tolerance 0.2` to test a tighter simulated TF allowance with the same mission and gates. [Hosted mission](https://github.com/DRG-X/roslens/actions/runs/48840658739)

Run the ROS-free status tests with `uv run --locked pytest -q fixtures/nav2`.

## Multiplexed velocity route

```sh
bash docker/test-nav2.sh --autonomous-fixture --velocity-mux \
  --amcl-transform-tolerance 0.2 --check-resources --include-snapshot
```

`--velocity-mux` requires the navigation smoke mission. The fixture remaps the controller, recovery behaviors, and docking server to separate unstamped `Twist` inputs. The Jazzy `twist_mux` output passes through the existing velocity smoother and collision monitor. The monitor is the sole publisher on the Gazebo bridge's `/cmd_vel` input. The mission checks each endpoint and type before sending its goal. The observer checks them again in every measured snapshot and includes the route in the JSON report. Docking execution and obstacle-stop behavior require separate tests.

The wrapper places the node-qualified remaps ahead of the stock composed-node remaps. `twist_mux` 4.5 uses stamped commands by default, so this fixture selects unstamped commands to match Jazzy's installed Nav2 and simulator endpoints. [Composable launch remapping](https://github.com/ros2/launch_ros/blob/97b758478d8bf343a1e83ab419210d790da53d80/launch_ros/launch_ros/actions/load_composable_nodes.py#L303-L313) · [Mux source](https://github.com/ros-teleop/twist_mux/blob/4.5.0/src/twist_mux.cpp#L78-L115)

## Simulated payload footprint

```sh
bash docker/test-nav2.sh --autonomous-fixture --velocity-mux --payload-footprint \
  --amcl-transform-tolerance 0.2 --check-resources --include-snapshot
```

The opt-in mission publishes a 0.48 m by 0.46 m rectangular clearance envelope to both costmaps. Each side extends beyond the stock 0.22 m radius. With 0.01 m of padding per edge, its enclosing radius is 0.347 m, within the reviewed route's 0.378 m minimum clearance. Before sending the navigation goal, the mission verifies that both costmaps publish the padded rectangle in their respective frames, regardless of the robot's position and heading. The report preserves the requested polygon, padding, and stamped vertices from both costmaps. The mission's publishers stay active through measurement. [Nav2 padding and transform](https://github.com/ros-navigation/navigation2/blob/58e4019eb149ed4387938d9cd13f38659b86f754/nav2_costmap_2d/src/footprint.cpp#L128-L152) · [Costmap publication](https://github.com/ros-navigation/navigation2/blob/58e4019eb149ed4387938d9cd13f38659b86f754/nav2_costmap_2d/src/costmap_2d_ros.cpp#L595-L602)

## Staged lifecycle bringup

```sh
bash docker/test-nav2.sh --autonomous-fixture --velocity-mux --payload-footprint \
  --staged-bringup --amcl-transform-tolerance 0.2 --check-resources --include-snapshot
```

`--staged-bringup` selects the installed launch file's `autostart:=false` mode. The mission waits for the managed lifecycle service advertisements and sends the localization manager one `STARTUP` request. After AMCL confirms the initial pose and publishes `map` to `odom`, it sends the navigation manager its `STARTUP` request. The existing mission deadline bounds both stages, and the report includes the observed transform timestamp. A rejected or timed-out startup ends the trial with the stage and service in its diagnostics. [Manager startup](https://github.com/ros-navigation/navigation2/blob/58e4019eb149ed4387938d9cd13f38659b86f754/nav2_lifecycle_manager/src/lifecycle_manager.cpp#L312-L326) · [Service contract](https://github.com/ros-navigation/navigation2/blob/58e4019eb149ed4387938d9cd13f38659b86f754/nav2_msgs/srv/ManageLifecycleNodes.srv)

## Tighter simulated transform allowance

```sh
bash docker/test-nav2.sh --autonomous-fixture --velocity-mux --payload-footprint \
  --staged-bringup --amcl-transform-tolerance 0.09 --simulated-lidar-rate 20 \
  --check-resources --include-snapshot
```

AMCL timestamps `map` to `odom` from the lidar scan time plus its transform tolerance. The installed Gazebo model uses a 5 Hz lidar. The opt-in fixture gives AMCL fresher readings by setting the Gazebo lidar to 20 Hz in a disposable copy of that model. The hosted goal succeeded and moved 0.413 m with zero errors and three warnings after warm-up. The run exceeded the 5% CPU limit. [Lidar model](https://github.com/ros-navigation/nav2_minimal_turtlebot_simulation/blob/b9d523ad7ea0e98174627fdefeb4b1ae9b515063/nav2_minimal_tb3_sim/urdf/gz_waffle.sdf.xacro) · [AMCL source](https://github.com/ros-navigation/navigation2/blob/58e4019eb149ed4387938d9cd13f38659b86f754/nav2_amcl/src/amcl_node.cpp#L724-L752) · [Hosted evidence](https://github.com/DRG-X/roslens/actions/runs/48957118193)

## Configured CPU qualification

Measure a complete 60-second parameter refresh cycle within a 70-second
window after the normal 60-second warmup. Use the following command on a
Linux Docker host from the root of a clean checkout. The Nav2 acceptance workflow also runs this short configured measurement on manual dispatch from `main`.

```bash
bash docker/test-nav2.sh --autonomous-fixture --velocity-mux --payload-footprint \
  --staged-bringup --amcl-transform-tolerance 0.09 --simulated-lidar-rate 20 \
  --check-resources --full-refresh
```

The configured resource gate and soak both require `active_streams` true
and an empty `demoted_topics` list. Inspect `stream_min_hz` for the minimum
one-second rate on each of `/clock`, `/tf` and `/scan`. A ten-second rolling
average cannot mask a silent one-second window. Positive activity alone
does not demonstrate full-rate intake. Compare rates to the configured
sources and keep the independent publisher-count controls. The report
retains demotions and rates even when CPU exceeds the budget.

Current rolling statistics exclude arrivals at or before each cutoff.
When a window splits a 250 ms bucket containing more than 256 messages,
`window_approximate` is true. The resource gate rejects such a window for
any required stream. [Rate counter benchmark](../../docs/adr/0003-nav2-observer-cpu.md#rolling-window-correction)

For a paired diagnostic on compatible revisions, use
`python3 docker/compare-nav2-observers.py BASELINE_SHA --configured --full-refresh`.
A complete comparison can still contain failing observations.

Run a separate diagnostic with `--phase-profile --full-refresh` in place of
`--check-resources --full-refresh`. It captures the first lidar demotion and
five highest observed CPU intervals from the start of warmup through the
complete refresh cycle, including phase timings, garbage collection and CPU
on other observer threads. Phase timings can overlap. Use the uninstrumented
run for acceptance measurements.

## External 24-hour soak

Use an always-on x86-64 or ARM64 Linux host with a local Docker Engine, Bash, Git and `uv`. The simulation container has an 8 GiB memory limit and can use up to four CPU cores. Allow disk space for the multi-gigabyte Nav2 image and Docker's writable layers. The build needs registry, ROS APT and locked Python wheel access. The simulation itself uses `--network none` and loopback-only DDS. Run in a persistent terminal so a disconnected SSH session leaves the process running.

Every measured observation must include active `/clock` traffic. A silent clock stops the run even when its publisher and the scan route remain visible in the ROS graph. The final JSON records mean and minimum observed clock rates. Each five-minute heartbeat includes the current observed clock rate.

### Start a run

From the root of a clean KBeacon checkout, run the following with Python 3.10 or later. Keep the host awake, connected to power, and running Docker throughout the trial. The default invocation builds the pinned simulation image, navigates a goal, warms up for 60 seconds and then measures for 86,400 seconds. Build, startup and shutdown add time. Resource failures are recorded throughout the run. A lost observer or failed simulation ends the run early.

```bash
python3 docker/nav2-soak.py
```

For a preflight on the same hardware, use `python3 docker/nav2-soak.py --short`. This measures 70 seconds after warmup. Both modes run the same configured mission, including the 20 Hz lidar. For a long run over SSH, use a persistent tmux session.

```bash
tmux new-session -d -s kbeacon-soak 'python3 docker/nav2-soak.py'
```

The runner prints a new evidence directory under `~/kbeacon-soaks`. Set `--output /path/outside/checkout` to change the parent. Each run creates its own directory. Check `REPORT.md` and its UTC update time while the test runs. A running report that stops updating after the first measurements needs investigation. Keep the checkout on the same revision. After a host reboot or interruption start a fresh run.

### Read the evidence

- `REPORT.md` presents the outcome, measured peaks and timestamps, minimum stream rates, per-topic demotions, finding counts and gate thresholds. The summary refreshes roughly every minute during measurement and on exit.
- `report.json` records the command, revision, Docker host, image ID, observer PID, progress, mission details and final measurements.
- `observations.jsonl` records each emitted sample during warmup and measurement, including CPU, RSS, bandwidth, clock, TF and scan rates, demotions and measured findings. Each row is flushed immediately.
- `run.log` contains timestamped build, readiness, mission, heartbeat and failure output. A complete run also saves `last-snapshot.json` with the final simulated graph.

The exit code is zero only for a complete passing trial. A failed trial finished measuring but missed a gate. Interrupted and incomplete trials preserve the observations available so far. Preserve the whole directory for diagnosis. An abrupt power loss may leave a running status in the most recent checkpoint.

Acceptance requires a complete 24-hour trial with all required streams active, zero demoted topics, peak CPU below 5% of one core, peak RSS at most 150,000,000 bytes, RSS growth at most 5% above the median of the first 60 measured observations, zero errors and at most three warnings. The short trial reports memory growth for information. A short pass alone cannot qualify the soak.
