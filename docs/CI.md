# Product CI

The `quickstart-smoke` job installs the locked Python and Node dependencies and runs `make test`. The ROS matrix then runs the same Docker fixture tests as local development on Humble, Jazzy and Lyrical. The matrix tests capture live graph snapshots, check QOS-001 against the captured evidence, and verify clock jump detection, publisher replacement and clean shutdown.

```bash
make setup
make test
make integration ROS_DISTRO=jazzy
```

## Branches and trust

Every pull request to `main`, including those from forks, runs Quickstart and the Humble, Jazzy and Lyrical matrix on ephemeral Ubuntu runners. Pushes to `main` and manual dispatches run the same suite. The four jobs allow up to 52 runner minutes in total. Confirm the included allowance and block paid overages before enabling hosted runs. [GitHub Actions billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions) · [GitHub budgets](https://docs.github.com/en/billing/how-tos/set-up-budgets)

Pull request workflows use read-only permissions, discard checkout credentials and receive no repository secrets. Keep GitHub Actions at the default read-only permission level and keep write tokens and secrets disabled for forks. Require review of outside contributions and protect `main` with pull request reviews, passing checks for Quickstart, each ROS distribution and secret scanning, and no force pushes or deletions. Enable secret scanning and push protection. Keep the default CodeQL setup disabled when using the advanced workflow here.

The [CodeQL workflow](../.github/workflows/codeql.yml) scans Actions, Python, JavaScript/TypeScript and C/C++ on `main` after pushes and once a week. Only those scans receive permission to upload code-scanning results. [Dependabot](../.github/dependabot.yml) proposes weekly updates to Actions, uv, npm and Docker dependencies. Confirm changes against upstream releases, including full action SHAs, before merging.

The [regression sample](../fixtures/ci_action/) is a separate manual dispatch on `main` with explicit permission to post one synthetic report to an open sample pull request in the same repository. It reads only the target metadata and checks out the reviewed dispatch commit. The [offline candidate](../.github/workflows/release-candidate.yml) runs on manual dispatch from `main` or a push there marked `[roslens candidate]`. Its locally signed artifacts stay on the disposable runner.

## Additional checks

Optional markers belong in the head commit message of a push to `main` unless a dedicated experiment branch is specified. A pull request title does not trigger these checks. For the two Nav2 comparison markers, the baseline is the experiment's merge base with `origin/main`. Run those checks before merging the experiment. Record both SHAs with the results. Historical run links below refer to the pre-split repository and may require access.

Use `[roslens live graph]` for the Jazzy live graph fault and healthy controls on Cyclone DDS and Fast DDS. The job requires all three TF-010 reasons with their exact affected frames.

Add `[roslens installation]` to run the offline pipx fixture in the Jazzy job. At `ab33a8c`, the packaged UI with MCP 1.30.0 exposed both live nodes in 4.70 s, refused an untrusted Host with HTTP 400 and passed an authenticated 80×24 SSH session. `pipx uninstall` removed the installed launcher, and an SQLite integrity check verified the captured data afterward. [Hosted install and uninstall](https://github.com/DRG-X/roslens/actions/runs/49082027458/job/150979360726)

## Nav2 simulation

The `main` and `ci/nav2-acceptance` branches support one explicit hosted short run with `[roslens nav2]` in the head commit message. The job uses a standard Ubuntu runner, a 25-minute timeout and the same health and resource gates as the local fixture. The job log retains the final synthetic snapshot for diagnosis.

Hosted checkpoint `12f6549` measured 16 snapshots after the 60-second warm-up. It found zero errors and up to 16 warnings across GRAPH-001, GRAPH-004, GRAPH-006, GRAPH-007, GRAPH-008 and TF-005. It recorded 21.276% mean observer CPU, 23.560% peak CPU, 102,187,008 bytes peak RSS and 332.7 Hz on `/clock` in the final snapshot. The warning and CPU limits failed. [Hosted measurement](https://github.com/DRG-X/roslens/actions/runs/48776201105)

At `5c33ad6`, clock ticks use a dedicated wait set and the observer processes the samples on its normal thread. The same hosted fixture measured 10.026% mean CPU, 15.042% peak CPU, 101,285,888 bytes peak RSS, and 335.488 Hz mean observed clock rate. The final snapshot measured 335.4 Hz. It again recorded zero errors and 16 warnings across the same six rule IDs. Lidar was demoted in all 16 samples. The unchanged warning and CPU gates remain open. [Hosted measurement](https://github.com/DRG-X/roslens/actions/runs/48779495166)

Use `[roslens nav2 profile]` on the `ci/nav2-acceptance` branch to obtain the diagnostic phase breakdown on a standard hosted runner. The unprofiled acceptance run has its own marker.

The diagnostic run at `316bb1d` profiled 15.263 seconds. The observer consumed 1.298 s of process CPU, including 1.041 s on the main thread and 0.257 s on other threads. The main thread spent 0.575 s in 1,077 executor calls, 0.293 s in 15 graph captures and 0.056 s in service polls. Time inside those phases can overlap callback measurements. The mean observed clock rate was 335.825 Hz. [Hosted phase profile](https://github.com/DRG-X/roslens/actions/runs/48836464012)

The explicit `--autonomous-fixture` profile retains Nav2 planning and recovery and uses the stock planner and controller IDs with known-pose docking. Its hosted run reached readiness in 8.07 s and recorded zero errors and 10 warnings over 16 samples. The same code with the default profile recorded 16 warnings and zero errors. The autonomous profile removed the planner selector, controller selector, assisted teleoperation and external docking perception inputs. The remaining warnings cover four unused input topics, two velocity routes, two BT helper parameter services, the GPS conversion client and AMCL's future TF stamp. [Autonomous run](https://github.com/DRG-X/roslens/actions/runs/48838350525) · [Default run](https://github.com/DRG-X/roslens/actions/runs/48838244097)

Request an autonomous hosted run with `[roslens nav2 autonomous]` on the `ci/nav2-acceptance` branch. Reproduce it locally with `bash docker/test-nav2.sh --autonomous-fixture --check-resources`. The job uses the same gates. The autonomous run measured 12.050% mean CPU, 15.936% peak CPU and 101,367,808 bytes peak RSS. The unprofiled default run at `e0fd43a` measured 16.996% mean CPU and 22.267% peak, with 331.475 Hz on the clock. These runs used separate hosted machines. The controlled endpoint benchmark measures Python wrapping overhead on the same graph and runner.

At `d74dd49`, the autonomous fixture received a real `/initialpose` and `/goal_pose` and returned a successful NavigateToPose action. The mission client recorded 0.413 m of odometry displacement. It kept the two pose publishers live through warm-up and measurement. The observer recorded zero errors and eight warnings. The two pose input warnings cleared. The remaining warnings cover two footprint input topics, two velocity routes, two BT helper parameter services, the GPS conversion client and AMCL's future TF stamp. [Hosted mission](https://github.com/DRG-X/roslens/actions/runs/48840658739) · [Mission fixture](../fixtures/nav2/)

The same mission at `0051bcc` with an explicit 200 ms AMCL transform tolerance succeeded with 0.412 m of odometry displacement. It recorded zero errors and seven warnings after warm-up and produced no TF-005 finding. The setting is local to the opted-in simulation. [Hosted AMCL check](https://github.com/DRG-X/roslens/actions/runs/48841965791)

The multiplexed mission at `0454233` verified the exact controller, recovery and docking command routes and the single final publisher from Collision Monitor to the simulator. It completed NavigateToPose with 0.414 m of odometry displacement and produced five warnings and zero errors. Both GRAPH-006 findings cleared. The remaining warnings covered two footprint inputs, two behavior-tree helper parameter services and the GPS conversion client. [Hosted velocity check](https://github.com/DRG-X/roslens/actions/runs/48905952000)

The payload mission at `9641f27` brought up localization and navigation in stages after two autostart attempts failed before AMCL activation. Both costmaps confirmed the padded 0.50-by-0.48 m footprint. NavigateToPose succeeded with 0.418 m of odometry displacement, and the observer recorded zero errors and four warnings. The final map-to-odom transform led the observed clock by 152 ms, above the 100 ms TF-005 threshold. At `78450a1` Gazebo exited before odometry on the first attempt. On retry at 90 ms AMCL tolerance the controller requested a transform 24 ms newer than the latest available and the action aborted. The stock simulated lidar publishes at 5 Hz. The next trial changes only the lidar rate in a disposable copy of its installed model to allow more frequent AMCL transform updates. [Staged payload run](https://github.com/DRG-X/roslens/actions/runs/48908791173) · [90 ms trial](https://github.com/DRG-X/roslens/actions/runs/48909451264) · [Lidar model](https://github.com/ros-navigation/nav2_minimal_turtlebot_simulation/blob/b9d523ad7ea0e98174627fdefeb4b1ae9b515063/nav2_minimal_tb3_sim/urdf/gz_waffle.sdf.xacro#L198-L210)

At `156eda9`, the configured 20 Hz Gazebo lidar and 90 ms AMCL tolerance supported a successful staged payload mission with 0.413 m of odometry displacement. The unchanged 60-second warm-up and 16 samples produced zero errors and three warnings. Both navigation behavior-tree helpers timed out on their parameter services and the waypoint follower's `/fromLL` client had no server. The run failed the 5% peak CPU requirement with 20.361% peak and 12.310% mean. Peak RSS was 101,646,336 bytes and the mean observed clock rate was 335.031 Hz. [Configured mission](https://github.com/DRG-X/roslens/actions/runs/48957118193)

Use `[roslens nav2 payload]` on `main` or `ci/nav2-acceptance` to qualify the same configured mission in a short hosted run. It uses the soak profile, the complete resource-sample requirement and the strict peak CPU and RSS gates.

At `f4b126b`, the configured mission again moved 0.413 m and recorded zero errors and three warnings after warm-up. Each of the 16 observations contained CPU and RSS. Peak CPU was 15.797%, peak RSS was 102,670,336 bytes, and the mean clock rate was 339.212 Hz. The run failed the peak CPU gate. [Current configured qualification](https://github.com/DRG-X/roslens/actions/runs/49082943819)

The installed Nav2 implementation creates the two behavior-tree helper nodes with parameter services and creates the `/fromLL` client during waypoint follower configuration. The fixture exercises ordinary pose navigation. These endpoints still qualify for GRAPH-007 and GRAPH-008 under the existing defaults. [Behavior-tree helper creation](https://github.com/ros-navigation/navigation2/blob/58e4019eb149ed4387938d9cd13f38659b86f754/nav2_behavior_tree/include/nav2_behavior_tree/bt_action_server_impl.hpp#L121-L147) · [Waypoint follower client](https://github.com/ros-navigation/navigation2/blob/58e4019eb149ed4387938d9cd13f38659b86f754/nav2_waypoint_follower/src/waypoint_follower.cpp#L89-L109)

On hosted Jazzy at `6366c93`, the paired endpoint benchmark measured 5.477 ms per snapshot with the public wrapper and 2.973 ms with direct access for Cyclone DDS. Fast DDS measured 5.499 ms and 3.152 ms. Each variant ran six 30-capture batches against eight fixture nodes and 192 endpoints, alternating order. The snapshots matched apart from capture time. The six distro and middleware lanes also matched every QoS field against the public wrapper, including publisher replacement. [Hosted benchmark](https://github.com/DRG-X/roslens/actions/runs/48839284009)

At `d98b3cd`, dynamic TF samples use a dedicated wait set. The default Nav2 fixture recorded 6.222% mean CPU, 8.101% peak CPU and 101,257,216 bytes peak RSS. The final snapshot measured 47.7 Hz for `/tf` and 340.8 Hz for `/clock`. The run again produced zero errors and 16 warnings. The 5% CPU limit remains open. [Hosted measurement](https://github.com/DRG-X/roslens/actions/runs/48840723480)

The service scheduler at `e99ed59` passed live service reuse, timeouts and finding recovery on both Jazzy middleware implementations. A paired unprofiled benchmark used one machine and image, with two passes per source revision and reversed order for the second pair. Mean observer CPU was 6.426–6.701% at `d98b3cd` and 6.291–6.741% at `5fdaf0a`. Peaks ranged from 9.0% to 12.0% across the four passes. Clock sampling remained above 333 Hz. The comparison found no repeatable CPU improvement from the later changes. Request the benchmark with `[roslens nav2 compare]` on `ci/nav2-performance`. [Timing run](https://github.com/DRG-X/roslens/actions/runs/48842598642) · [Paired comparison](https://github.com/DRG-X/roslens/actions/runs/48906131152)

```sh
ROSLENS_RULE_SUITE=graph-cpu-native bash fixtures/ws_m1_rules/run.sh jazzy \
  rmw_cyclonedds_cpp rmw_fastrtps_cpp
```

The network-isolated Jazzy TurtleBot3 runner waits for an active navigator, simulation clock and visible lidar, then warms up for 60 seconds. It reports peak findings and observer resource usage during 15 seconds of samples. Add `--check-resources` to require peak CPU below 5% and RSS at most 150 MB. `--soak` extends the same gates to 24 uninterrupted hours and compares peak RSS with the median of the first 60 post-warm-up measurements. Both checks require CPU and RSS in every measured snapshot. The soak logs elapsed time, sample count, observer PID and peak RSS at the start of measurement and every five minutes. The final report records actual elapsed measurement time. [External host evidence capture](../fixtures/nav2/README.md#external-24-hour-soak)

```sh
bash docker/test-nav2.sh --check-resources
bash docker/test-nav2.sh --autonomous-fixture --velocity-mux --payload-footprint \
  --staged-bringup --amcl-transform-tolerance 0.09 --simulated-lidar-rate 20 --soak
```

Use `bash docker/test-nav2.sh --profile` for diagnostics. This separate run prints a Python profile and flags its measured results as profiled.

Use `bash docker/test-nav2.sh --phase-profile` to measure observer-thread CPU by phase after the same warm-up. The report includes process CPU, observer-thread CPU and time attributed to the executor, graph capture, service polling, subscription reconciliation, statistics and serialization. Use an unprofiled run for resource acceptance.

At `bf66f50`, the live observer decodes fixed-width CDR1 clock ticks directly and uses the generated ROS decoder for other representations and explicit field sampling. Four stock Nav2 measurements on one hosted runner alternated baseline `d7066c2` and the candidate. The median of per-run mean CPU readings fell from 8.064% to 7.626%, and the candidate observed 336.575–337.188 Hz on `/clock`. Candidate peak CPU was 10.370–11.097% and peak RSS stayed below 103 MB. The three-distro matrix passed typed-clock replacement and exact jump tests with the change. [Paired Nav2 benchmark](https://github.com/DRG-X/roslens/actions/runs/49007276494) · [ROS matrix](https://github.com/DRG-X/roslens/actions/runs/49008138081)

The stock graph guard trial at `b843d0e` reduced median mean observer CPU from 7.960% to 7.501% in an alternating comparison against `8bec28a`. Candidate peak CPU was 12.007–13.091% and baseline peak was 10.562–11.651%. Both candidate runs recorded zero errors, 16 stock-profile warnings and at least 336 Hz on `/clock`. The peak CPU limit remains open. [Paired graph guard benchmark](https://github.com/DRG-X/roslens/actions/runs/49009742387)

The follow-up at `8bea5b8` serialized cached topology only on quiet graph polls. Median mean CPU was 9.390% against 9.458% for the baseline. Candidate and baseline peak ranges overlapped. The two trials showed no repeatable peak improvement, so `288e186` removed the graph cache. The improved clock decoder passed its own comparison. [Follow-up benchmark](https://github.com/DRG-X/roslens/actions/runs/49010953917)

Two service-client cache trials ran on `ci/nav2-acceptance`. Reusing clients after a submitted timeout at `bf79ce8` measured a 6.884% median mean against 6.930% for production, with overlapping peak ranges of 8.762–9.143% and 9.028–9.442% respectively. Raising that candidate's cache bound from 16 to 64 at `f4ea5c3` increased median mean CPU from 7.874% to 8.921%, with candidate peaks of 10.545–12.975%. The production branch retains the original bound and timeout behavior. [Timeout trial](https://github.com/DRG-X/roslens/actions/runs/49051000475) · [Capacity trial](https://github.com/DRG-X/roslens/actions/runs/49051811726)

The native observer wait-set trial at `83b172f` reduced median mean CPU from 7.113% to 6.817%, while its peaks rose from 9.575–9.750% to 10.164–10.861%. Each candidate run measured 335.288 Hz or more on `/clock` with 16 samples, zero errors and 16 stock-profile warnings. The implementation lives on the executor experiment branch. [Paired CPU trial](https://github.com/DRG-X/roslens/actions/runs/49080171542)

A separate same-run phase comparison at `66fba1e` measured 343–356 ms of executor thread CPU in 689–691 calls at baseline and 184–195 ms in 411–418 calls with the dedicated wait set. Endpoint reads took 260–287 ms and CPU on other observer threads took 388–405 ms. Each observation was approximately 15.3 seconds. Phase instrumentation adds overhead, so use the separate unprofiled measurements for peak acceptance. [Phase comparison](https://github.com/DRG-X/roslens/actions/runs/49081084967)

The native clock intake trial at `e29ec14` confirmed both candidate runs processed live ROS samples in the same observer process. Candidate mean CPU was 5.183–5.296% with 7.458–9.093% peaks. The production baseline on that runner measured 5.194–5.229% mean and 6.989–7.075% peak, with 336.656–339.019 Hz clock coverage. The prototype remains on its experiment branch. [Native clock comparison](https://github.com/DRG-X/roslens/actions/runs/49081883931)

The configured lifecycle comparison at `2691cda` lowered median mean CPU from 8.382% to 7.464%. Candidate peaks were 13.689–14.311%, and baseline peaks were 13.922–15.062%. All four runs completed the staged goal and recorded zero errors and three warnings. The trial remains experimental while transition-driven service refresh and publisher replacement are verified. [Configured lifecycle comparison](https://github.com/DRG-X/roslens/actions/runs/49083442080)

Use the configured mission for paired CPU work. The comparator runs the checkout and the baseline on one runner and one image, in candidate, baseline, baseline, candidate order. It keeps the exact peak, mean, RSS, clock coverage and mission outcome for each measurement.

```sh
baseline=$(git merge-base origin/main HEAD)
test "$baseline" != "$(git rev-parse HEAD)" && python3 docker/compare-nav2-observers.py "$baseline" --configured
```

Add `--phase-profile` for the separate attribution run. The comparator retains each measured over-budget result. A confirmed Gazebo exit before observer startup during the configured mission gets one restart with the same image and an explicit retry count in the result. The combined experiment at `dc3ebf9` exited 255 before odometry and never spawned its observer. [Failed simulator run](https://github.com/DRG-X/roslens/actions/runs/49084272857) · [CPU decision](adr/0003-nav2-observer-cpu.md)

The Cloud soak attempt at `8bec28a` entered measurement at 18:45 UTC on 12 December 2026 after a successful configured goal. Its last heartbeat recorded the same observer PID at 301.106 s with 301 measurements and 101,236,736 bytes peak RSS. The observer and staged tmpfs were absent after the Cloud runtime restarted. A rerun must start from warm-up on a host that can sustain all 86,400 measured seconds. The preceding short control on the same two-core Cloud allocation completed the goal with 0.413 m of odometry movement, zero errors and four warnings, including a PERF-007 cgroup throttle. It used 101,621,760 bytes peak RSS and 25.708% peak CPU.

Set `ROSLENS_NAV2_USE_LOCAL_IMAGE=1` to reuse the installed Nav2 fixture image. The runner resolves the local image ID before launching the network-disabled container.

The isolated Jazzy and Cyclone DDS comparison used the same pinned image and a three-CPU container for both runs. The baseline was `ef1f44e`. Both runs produced 16 post-warm-up samples with the same finding IDs, a peak of one error and 16 warnings, and lidar sampling demoted throughout.

| Observer measurement | Baseline | Sampling callback group |
| --- | ---: | ---: |
| Mean CPU as a percentage of one core | 35.15% | 33.35% |
| Peak CPU as a percentage of one core | 39.76% | 37.64% |
| Peak RSS (bytes) | 102,195,200 | 101,240,832 |
| Executor thread CPU over the measured window | 4.442 s | 4.244 s |
| Graph capture thread CPU over the measured window | 0.403 s | 0.365 s |

The executor accounted for about 88% of observer-thread CPU in both runs. The result covers one profiled comparison and leaves the Nav2 health and CPU limits open.

A later pair of experiments compared `5ef29c8` with a steady-clock timer that wakes the same single-threaded executor every 40 ms. Both pairs used the same cached Jazzy and Cyclone DDS fixture image, three-CPU container setting, 60-second warm-up and phase profiler. The second pair ran the candidate first.

| Measurement | First baseline | First timer | Second baseline | Second timer |
| --- | ---: | ---: | ---: | ---: |
| Mean CPU as a percentage of one core | 36.032% | 28.167% | 40.833% | 43.707% |
| Topic receive callbacks | 5,041 | 3,188 | 5,077 | 4,978 |
| Post-warm-up snapshots | 16 | 16 | 16 | 15 |

All four runs recorded zero errors and up to 16 warnings. The lower first-pair CPU result coincided with fewer observed callbacks. The timer candidate stayed in the experiment, and the CPU and warning limits remain pending.

A follow-up profile sampled the callback bodies separately. The executor used 4.184 s of observer-thread CPU, of which 0.335 s came from the 5,497 topic sampling callbacks. The sampled snapshots recorded 27 topics placed on demand by the observer budget and produced PERF-008. The sole system-time node in the final snapshot was the launch helper.

The fixture now enables simulated time on the launch helper through the launch context, alongside the existing Nav2 launch argument. In a subsequent unprofiled run, all observed clock settings agreed and the peak error count was zero. The fixture still reported up to 16 warnings, 37.384% mean CPU, 41.587% peak CPU and 100,216,832 bytes peak RSS. The warning and CPU gates remain pending. [Launch helper implementation](https://github.com/ros2/launch_ros/blob/97b758478d8bf343a1e83ab419210d790da53d80/launch_ros/launch_ros/ros_adapters.py)

Add `--include-snapshot` to retain the final observed graph alongside the summary. The capture on rebuilt image `sha256:6b60ecb104baee7cefba6b59cfc68c4031f70278d89bbc9df185cf0308f9b0d0` again reported zero errors and up to 16 warnings after warm-up. It averaged 43.662% observer CPU with a 50.605% peak. The final `map` to `odom` transform was 886 ms ahead of the observed simulation clock. The captured AMCL node had a 1 s transform tolerance, and Nav2 AMCL 1.3.14 adds that configured tolerance to the laser scan stamp when sending `map` to `odom`. [AMCL implementation](https://github.com/ros-navigation/navigation2/blob/1.3.14/nav2_amcl/src/amcl_node.cpp#L735)

Offline Doctor on that retained capture reported `/amcl` as a candidate with a declared 1,000 ms tolerance alongside the measured 886 ms lead. Unit verification excluded a publisher on a different TF topic. TF-005 remained a warning. [Rule evidence](rules/TF-005.md)

The service client cache can keep idle ROS handles out of the executor wait set while retaining service discovery and reuse. Two Jazzy and Cyclone DDS profile pairs used the cached Nav2 image above with three CPUs, 60 seconds of warm-up and 16 measured samples per run. The second pair ran the candidate first.

| Measurement | First baseline | First candidate | Reverse baseline | Reverse candidate |
| --- | ---: | ---: | ---: | ---: |
| Mean observer CPU as a percentage of one core | 47.898% | 42.501% | 47.974% | 32.081% |
| Executor thread CPU per spin | 1.053 ms | 0.900 ms | 1.051 ms | 0.796 ms |
| Topic receive callbacks | 5,268 | 5,446 | 5,321 | 4,140 |
| Peak RSS | 101,064,704 B | 100,921,344 B | 102,273,024 B | 102,154,240 B |

The reverse candidate overlapped a local test run and processed fewer messages. The first candidate processed more callbacks than its baseline and used less CPU per spin. All four runs reported the same finding rule IDs, zero errors and up to 17 warnings. The 5% CPU limit, warning limit and soak remain pending. [rclpy wait-set filtering](https://github.com/ros2/rclpy/blob/f4737a084c8ea4143cf0fdfe6565f327dae940d0/rclpy/rclpy/executors.py#L692-L703)

With the change applied, Jazzy Fast DDS and Cyclone DDS passed the cache lifecycle and live finding timing checks. GRAPH-007 opened 2.035 s and 2.000 s after the third submitted timeout and resolved 4.946 s and 4.969 s after recovery. Its raw opening times remained 13.992 s and 13.962 s. [Graph timing fixture](../fixtures/ws_m1_rules/TIMING.md)

A separate-clock executor prototype ran in the network-isolated Jazzy and Cyclone DDS image with a 320 Hz configured `/clock`, one heartbeat and 80 idle topics. In the candidate-first pair, each run supplied 14 measured snapshots after 12 s of warm-up and placed up to seven topics on demand.

| Synthetic clock measurement | Prototype | Current observer |
| --- | ---: | ---: |
| Mean CPU as a percentage of one core | 13.930% | 30.793% |
| Peak CPU as a percentage of one core | 19.421% | 33.808% |
| Mean observed `/clock` rate | 308.829 Hz | 318.071 Hz |
| Peak RSS | 74,604,544 B | 74,387,456 B |

The earlier baseline measured 31.182% mean CPU and 318.936 Hz. The first prototype attempt observed a sample newer than its statistics timestamp. The successful scratch rerun took the timestamp inside the sampling lock. Measure the publisher rate independently before attributing the difference in observed clock rates. Nav2 CPU, warning and soak acceptance remain pending.

A follow-up compared the shipped clock wait set with `ddfefd1` using a separate publisher process with an independent counter, 80 idle topics, and a 320 Hz timer. The two tests used the same network-isolated Jazzy image and two-CPU limit.

| Middleware | Baseline published / observed Hz | Wait set published / observed Hz | Baseline / wait set mean CPU |
| --- | ---: | ---: | ---: |
| Cyclone DDS | 299.27 / 301.55 | 293.74 / 291.46 | 39.71% / 9.64% |
| Fast DDS | 303.10 / 303.68 | 291.17 / 292.42 | 36.35% / 10.49% |

The observed rates tracked the measured publisher within 0.8% in the four runs. Both versions retained the backward clock jump. The hosted matrix verified the exact two-second jump, the recovered publisher and clean shutdown on both middleware implementations for Humble, Jazzy and Lyrical. [Hosted matrix](https://github.com/DRG-X/roslens/actions/runs/48779495121)

```sh
ROSLENS_RULE_SUITE=clock-throughput bash fixtures/ws_m1_rules/run.sh jazzy \
  rmw_cyclonedds_cpp rmw_fastrtps_cpp
```

The live observer also read lifecycle state `unconfigured` and the declared parameter `probe_value=42` from a disposable ROS node on Humble, Jazzy and Lyrical. Both Fast DDS and Cyclone DDS passed on each distribution in network-isolated local containers, and each fixture shut down cleanly.

## Live rule matrix

The live graph-profile control passed on Jazzy Fast DDS and Cyclone DDS. It
checks GRAPH-009 against a missing and then matching action server and QOS-008
against mixed and then matching publisher reliability.

```sh
ROSLENS_RULE_SUITE=graph-profiles bash fixtures/ws_m1_rules/run.sh jazzy \
  rmw_fastrtps_cpp rmw_cyclonedds_cpp
```

The TF evidence control uses a real single-sample TF2 buffer to reproduce an
exact 5 ms extrapolation and live comparable bandwidth to exercise the TF-009
threshold. Both Jazzy middleware implementations passed.

```sh
ROSLENS_RULE_SUITE=tf-evidence bash fixtures/ws_m1_rules/run.sh jazzy \
  rmw_fastrtps_cpp rmw_cyclonedds_cpp
```

The network-isolated Docker matrix exercises 27 named M1 conditions and the basic healthy controls on all supported ROS distros and middleware implementations. The baseline integration adds GRAPH-001 and TF-003. The Humble and Lyrical Cyclone DDS timing controls passed on quiet reruns after producing PERF-002 during concurrent builds.

```sh
bash fixtures/ws_m1_rules/run.sh jazzy rmw_fastrtps_cpp rmw_cyclonedds_cpp
ROSLENS_RULE_SUITE=tf-perf bash fixtures/ws_m1_rules/run.sh humble rmw_cyclonedds_cpp
ROSLENS_RULE_SUITE=tf-perf bash fixtures/ws_m1_rules/run.sh lyrical rmw_cyclonedds_cpp
```

The Jazzy diagnostic array fixture checks both ROS topics in the live and one-shot observer. It verifies reception of an aggregate published before the observer started, raw severity recovery, and redaction in both captures. Request it with `[roslens diagnostics]` on `main`. Both middleware implementations passed at `e4fb78b`. [Hosted verification](https://github.com/DRG-X/roslens/actions/runs/48956542059)

```sh
ROSLENS_RULE_SUITE=diagnostics bash fixtures/ws_m1_rules/run.sh jazzy \
  rmw_cyclonedds_cpp rmw_fastrtps_cpp
```

The live source-to-runtime drift fixture at `023e1c3` matched a declared three-node control on both Jazzy middleware implementations. It then introduced a stopped standby node, a runtime-only node, a locally constructed Python node renamed with matching topics, an absent publisher, a QoS change and a type change. Request it with `[roslens runtime diff]` on `main`. [Hosted verification](https://github.com/DRG-X/roslens/actions/runs/48958791676)

```sh
ROSLENS_RULE_SUITE=runtime-diff bash fixtures/ws_m1_rules/run.sh jazzy \
  rmw_cyclonedds_cpp rmw_fastrtps_cpp
```

The Jazzy workspace join fixture also exercised four original runnable packages in the parameter and timer workspaces. On both middleware implementations, it verified exact anchors for `/lab/batch_probe`, `/lab/name_probe`, `/lab/parameter_probe` and `/lab/timer_rate_probe`, including the live `/lab/timer_rate` publisher. Scanning the wider batch workspace correctly returned both competing declarations without selecting a source. [Fixture](../fixtures/ws_runtime_diff/verify_applications.py)

At `a82c565`, all 18 captures of the three base C++ fault workspaces matched their exact declared ROS node names across Humble, Jazzy and Lyrical on both middleware implementations. The graph joins reported no differences between the intended fault declarations and their running endpoints. Request the check with `[roslens runtime workspaces]`. [Hosted captures](https://github.com/DRG-X/roslens/actions/runs/49010361587)

At `ed1f83c`, the Jazzy live drift fixture also proved that an unrelated `/spare/sensor` stays separate from the explicitly declared `/fleet/sensor`. Both middleware implementations matched the declared node and reproduced all four drift fields. The M0 matrix repeated the base workspace joins and ran the nested parameter override fixture successfully on all three distros and both middleware implementations. Humble used dotted declarations with an empty batch namespace to match its override lookup order. [Hosted verification](https://github.com/DRG-X/roslens/actions/runs/49052161916)

```sh
captures=$(mktemp -d)
ROSLENS_SNAPSHOT_DIR="$captures" make integration ROS_DISTRO=jazzy
uv run --locked python fixtures/ws_runtime_diff/verify_m0.py "$captures" jazzy
```

## Dashboard checks

The `[roslens dashboard performance]` commit marker runs the strict graph and table benchmarks on `main`. A manual Quickstart dispatch on `main` with `qualify_dashboard` enabled runs the full dashboard browser suite and the strict repetitions. At `57e3538`, the standard Ubuntu 24.04 runner and Chrome 158 passed 168 graph measurements in four repetitions, including first interactions. The maximum was 47.9 ms. Four separate 10,000-topic table runs measured 60.000–60.003 fps. Each kept the requested row mounted in every frame and mounted at most 27 rows. The workflow uses a single browser test worker and treats both budgets as failures when exceeded. [Hosted benchmark](https://github.com/DRG-X/roslens/actions/runs/49146509856/job/151183333143)

At `1b3e0d9`, retaining the overview and most recent namespace improved many filter transitions. Later checks still reached 185.3 ms on a repeated rate overlay, 127.2 ms on a repeated search and 245.4 ms on a first inspection.

At `df2a737`, overlay updates change labels without replacing edges, and the graph prepares initial namespace layouts when the browser is idle. The 100 ms gate now covers first interactions as well as repeated ones. Four dedicated Chromium repetitions and the full suite recorded 35 first and 175 repeated interactions within the gate. The maximum was 98.4 ms. The full suite passed 20 cases and skipped the local Docker scaffold exercise. The 10,000-topic table reached 53.34 mean fps with at most 27 mounted rows in that run. [Browser benchmark](../packages/web/tests/graph-performance.spec.mjs)

Four more dedicated Chromium repetitions at `d9ca70d` passed all 168 graph measurements, with a 92.5 ms maximum. Five separate runs of the 10,000-topic table at `a7a6a4a` mounted at most 27 rows. Four measured 60.003 mean fps, and one measured 57.604 mean fps with four frames longer than 25 ms. The table's repeatable 60 fps target remains open. [Table benchmark](../packages/web/tests/table-performance.spec.mjs)

At `ced88fd`, one of four strict Chromium graph repetitions passed on the current Cloud worker. Across 168 measurements the maximum was 155.5 ms on initial namespace navigation. Repeated search, namespace, rate overlay and zoom also had individual samples above 100 ms. All four repetitions completed the same interaction and isolation assertions. A viewport retention trial missed the budget in all four runs, reaching 251.9 ms on first namespace navigation. Production keeps the earlier viewport behavior. [Graph benchmark](../packages/web/tests/graph-performance.spec.mjs)

At `ed1f83c`, Chromium passed 20 browser cases with the dense recording and mock provider enabled. The local Docker scaffold case was skipped. All 42 graph timings in that run were at most 83.5 ms. The 10,000-topic table measured 60.003 mean fps with 27 mounted rows and zero frames longer than 25 ms. [Graph benchmark](../packages/web/tests/graph-performance.spec.mjs)

The strict table benchmark checks that the requested row is mounted at each measured frame and requires 120 scroll frames in at most two seconds. An isolated release-build run passed two of five repetitions at 60.003 fps. The other three measured 58.066–59.506 fps. Every repetition kept the requested row mounted and used at most 27 rows. The separate 60 fps acceptance target remains open. [Table benchmark](../packages/web/tests/table-performance.spec.mjs)

At `fdfe2bd`, all five strict table repetitions missed the 60 fps budget on the current Cloud worker, ranging from 25.175 to 50.000 fps. A CSS containment trial also missed all five, ranging from 22.223 to 38.301 fps, and was removed. Both series kept every requested row mounted, mounted at most 27 rows, and passed keyboard navigation and filtering. The runs were sequential and do not attribute the difference to CSS. [Table benchmark](../packages/web/tests/table-performance.spec.mjs)

```sh
ROSLENS_CHROMIUM=/usr/bin/chromium ROSLENS_TABLE_BUDGET=1 \
  npm run test:browser --prefix packages/web -- table-performance.spec.mjs --repeat-each=5
```

```sh
ROSLENS_CHROMIUM=/usr/bin/chromium ROSLENS_GRAPH_BUDGET=1 \
  npm run test:browser --prefix packages/web -- tests/graph-performance.spec.mjs --repeat-each=4
```

The workspace package was rebuilt with the dashboard and installed from local wheels in a fresh CPython 3.12.14 environment. Runtime dependencies were verified against `uv.lock` hashes and `uv pip check` passed. The installed `lens server` served its bundled UI and the recorded CMake launch fixture with only a loopback interface available. The launch API reported `/lab/stream` and the graph comparison matched it with no mismatches. Atomically replacing the configured private topic advanced the source revision from 1 to 2 in 327 ms and surfaced the endpoint mismatch at the publisher call. The installed dashboard displayed launch evidence at 90% confidence and highlighted `src/cmake_join_probe/src/driver.cpp:7:14`. Sandboxed Chromium verified focus restoration on close and reported zero Axe violations, external requests or page errors. [CMake fixture](../fixtures/ws_launch_graph/) · [Browser fixture](../packages/web/tests/dashboard.spec.mjs)

The later wheel build at `cb4322b` installed the workspace and bag packages in a fresh Python 3.12.14 environment and passed the dependency check for 55 installed packages. With only loopback available, the installed CLI returned four messages for the recording question, exported exact workspace SARIF locations, and returned a read-only MCP manifest patch. The wheel included the dashboard repair preview bundle. The same checkpoint passed 475 Python tests, 22 editor tests, and the 110-case local Copilot evaluation.

Build the application and run strict browser timings against the synthetic 300-node graph fixture.

```sh
npm run build --prefix packages/web
ROSLENS_GRAPH_BUDGET=1 ROSLENS_CHROMIUM=/usr/bin/chromium \
  npm run test:browser --prefix packages/web -- graph-performance.spec.mjs
```

For the local dashboard accessibility audit, install Lighthouse 13.6.0 in a disposable tooling directory, then serve the recorded fixture on loopback with `ROSLENS_DASHBOARD_TEST_PORT=38184 uv run --locked python packages/web/tests/fixture_server.py`. Run Lighthouse with `CHROME_PATH=/usr/bin/chromium`, `http://127.0.0.1:38184/`, `--only-categories=accessibility` and `--chrome-flags='--headless=new --disable-dev-shm-usage'`. The verified navigation audit scored 100 with no run warnings.

The topic table fixture serves 10,000 synthetic rows on loopback and records 120 scrolling frames. Three sandboxed Chromium runs reached the populated overview in 534–796 ms, mounted at most 27 data rows, and measured 59.51–60.00 mean frames per second. The 95th-percentile frame interval was 16.7–16.8 ms. Each run also focused the first and last virtual rows, moved focus with the arrow keys, filtered to one row and made zero external requests.

A later quiet run found 110.6 ms when clearing graph search and 103.1 ms when selecting a namespace. After isolating graph layout and replacing interactive handle components with static anchors, all 70 timed interactions in two runs met the unchanged 100 ms gate. The slowest interaction was 85.0 ms. The same two runs mounted at most 27 table rows and reached the populated overview in 514 and 542 ms. With memoized visible rows and deferred topic formatting, the table recorded 59.51 and 60.00 mean fps. One scroll run had a single frame above 25 ms. Repeatable 60 fps remains pending.

```sh
ROSLENS_CHROMIUM=/usr/bin/chromium npm run test:browser --prefix packages/web -- \
  table-performance.spec.mjs --repeat-each=3
```
