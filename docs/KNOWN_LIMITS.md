# Known limits

## Observer CPU and memory

The full Nav2 TurtleBot3 simulation exceeded the target of **less than 5% of one CPU core at peak**. The observer can affect the workload it measures. Benchmark on a simulator first and compare with the observer disabled.

| Historical run | CPU mean | CPU peak | Peak RSS | Coverage |
| --- | ---: | ---: | ---: | --- |
| [Batched observer at a64da6f](https://github.com/DRG-X/kbeacon/actions/runs/52079386802) | 8.064% | 16.575% | 102,989,824 bytes | 71 observations, lidar at least 19 Hz, 43 other topics demoted |
| Worker control at b9f3eca, first slot | 5.218% | 8.805% | 101,765,120 bytes | Short comparison before the current stream qualification |
| Full refresh at dffdf53 | 8.419% | 13.560% | 107,999,232 bytes | 71 observations in 70.974 s, no automatic demotions |
| Profiled control at e48c611 | 12.250% | 16.264% | 108,494,848 bytes | 16 observations, no automatic demotions |

These are separate short runs with different controls. The profiled run includes instrumentation. They do not bound worst-case use. Earlier experiments measured higher peaks. The short measurements were below 150 MB RSS. The uninterrupted 24-hour test for at most 5% RSS growth remains open.

The tests used standard GitHub-hosted Ubuntu 24.04 Linux runners with Docker, ROS 2 Jazzy, Gazebo and the configured Nav2 pose mission. An exact CPU model and dedicated reference machine have yet to be established for these results. CPU is process CPU time divided by elapsed time, expressed as a percentage of a single core. The full refresh retained minimum clock, TF and lidar rates of 299, 55 and 19 Hz. See the [measurement record](adr/0003-nav2-observer-cpu.md), [qualification procedure](../fixtures/nav2/README.md#configured-cpu-qualification) and [soak procedure](../fixtures/nav2/README.md#external-24-hour-soak).

## Reducing traffic

Measuring a topic requires receiving messages. Heavy message types start on demand. Leave unneeded subscriptions off and use header or field sampling only on the topics you are investigating. The governor can demote sampled topics to on-demand mode. After three consecutive CPU overruns, it selects the busiest eligible topic by recent message count. It preserves LaserScan and idle subscriptions during CPU-only pressure. Memory or bandwidth overload can still demote a laser scan, with the highest bandwidth eligible topic selected first. [PERF-008](rules/PERF-008.md) explains the evidence lost when that happens. There is no qualified low-overhead preset. Further optimization and reference hardware testing remain open.

KBeacon is a development and diagnostics tool. It is not a safety-critical monitor and never actuates the robot.
