# Doctor false-positive audit

Doctor evaluated 10 released ROS 2 upstream applications across 11 captures. The audited workloads were the Jazzy demo talker/listener, a configured TurtleBot3 Nav2 mission, and eight standalone Jazzy applications exercised with simulated inputs. A separate injected QoS mismatch served as a positive control. Each standalone case verified a concrete output and remained live for a 34-second observation. The manifest records package versions, successful outputs, snapshot checksums and per-finding adjudications. [Corpus manifest](../fixtures/doctor_corpus/corpus.json) · [Capture driver](../fixtures/doctor_corpus/live_cases.py)

| Application | Observed result |
| --- | --- |
| ROS 2 demos | Healthy talker and listener communicated without findings. |
| Nav2 | NavigateToPose succeeded and moved the simulated TurtleBot3 0.413 m. |
| diagnostic_aggregator | A healthy sensor status appeared in the aggregate array. |
| imu_filter_madgwick | Simulated stationary IMU samples produced normalized orientations. |
| joint_state_publisher | The model's revolute joint appeared in the state stream. |
| laser_filters | The filter replaced the out-of-range measurement and preserved the valid measurement. |
| pointcloud_to_laserscan | A simulated point at one meter produced a matching laser reading. |
| robot_state_publisher | The simulated fixed sensor transform named the expected parent. |
| topic_tools | The relay delivered the fixture string unchanged. |
| twist_mux | The configured simulated velocity source reached the output. |

## Findings by rule

Confirmed observations include both injected faults and measured conditions such as sampler demotions. Benign observations genuinely occurred but posed no fault for the exercised workload. The audit labels a report a false positive when the capture contradicts the asserted condition. It recorded 28 confirmed findings, 67 benign findings, zero false positives under that definition and zero unreviewed findings. The QoS fault control opened as expected. The benign count shows where a healthy workload still produced advisory noise.

| Rule | Confirmed | Benign | False positives | What the audit observed |
| --- | ---: | ---: | ---: | --- |
| GRAPH-001 | 0 | 2 | 0 | Optional inputs without publishers in the exercised profile. |
| GRAPH-002 | 0 | 50 | 0 | Unconsumed application or telemetry outputs. |
| GRAPH-007 | 0 | 2 | 0 | Optional BT helper parameter services timed out during the successful mission. |
| GRAPH-008 | 0 | 1 | 0 | The pose-only mission did not use the optional GPS conversion service. |
| PERF-004 | 0 | 12 | 0 | A large share of observed traffic on otherwise healthy routes. |
| PERF-008 | 24 | 0 | 0 | The observer explicitly recorded the topic demotions. |
| QOS-001 | 1 | 0 | 0 | The deliberately injected reliability mismatch. |
| QOS-008 | 2 | 0 | 0 | The captured endpoint profiles included mixed reliability. |
| TF-009 | 1 | 0 | 0 | The captured TF stream had the reported traffic share. |

Other rules did not report on these captures. The audit measures this corpus and its exercised behaviors. These results do not estimate prevalence across arbitrary deployments.

## Tuning

On the Nav2 pilot capture, GRAPH-002 originally reported 18 benign action status and feedback topics. The rule now excludes those outputs when the action server, publisher and exact protocol type corroborate the topic. Replaying the same capture removed all 18, preserved 48 application and telemetry findings, and retained the injected QOS-001 mismatch. The other two GRAPH-002 results in the larger corpus come from additional applications. The 30-second absence window for application topics remains in force. Tests preserve reports when the name only looks like an action endpoint or an unrelated publisher also uses the topic. [Rule and tests](rules/GRAPH-002.md) · [Pilot manifest](../fixtures/doctor_corpus/pilot.json) · [ROS 2 action protocol](https://github.com/ros2/design/blob/93a415bf92851d37fce6f83215c521658e20c93/articles/actions.md#goal-status-topic)

## Reproduce

Replay the checksummed snapshots through the installed Doctor from the repository root. The command fails for fewer than ten distinct upstreams, an unreviewed finding or a missed confirmed control.

```sh
uv run --locked python fixtures/doctor_corpus/audit.py fixtures/doctor_corpus/corpus.json --require-public-stacks 10
```

For a fresh live capture, use Ubuntu 24.04 and ROS 2 Jazzy with the upstream packages listed below. The verified base was the official ROS Jazzy image at digest `sha256:5147d3ae250ce754afd399f6bfec15b33dd4e473ca357e30432a3182031bfad6`. The audit used released ROS apt packages, verified against the signed repository metadata. Install the Python dependencies with `uv sync --locked` and source Jazzy inside an isolated Linux network namespace with only a running loopback device. Source the base overlay before RosLens so the executable uses the actual distribution packages.

```sh
sudo apt-get install ros-jazzy-robot-state-publisher ros-jazzy-joint-state-publisher \
  ros-jazzy-topic-tools ros-jazzy-twist-mux ros-jazzy-diagnostic-aggregator \
  ros-jazzy-imu-filter-madgwick ros-jazzy-laser-filters ros-jazzy-pointcloud-to-laserscan
```

Use the Python 3.12 checkout environment from inside that namespace. Each command prints one JSON object with readiness evidence and a live snapshot. Review fresh findings against the exercised application before updating the manifest. [Demos fixture](../fixtures/snapshots/README.md) · [Nav2 fixture](../fixtures/nav2/README.md) · [Verified Nav2 capture](https://github.com/DRG-X/roslens/actions/runs/49082943819)

```sh
source /opt/ros/jazzy/setup.bash
export RMW_IMPLEMENTATION=rmw_fastrtps_cpp ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
for case in diagnostic-aggregator imu-filter joint-state laser-filter pointcloud-scan \
  robot-state topic-relay twist-mux; do
  .venv/bin/python fixtures/doctor_corpus/live_cases.py "$case" > "$case.json" || break
done
```
