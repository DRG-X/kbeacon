# PERF-007 · Observed host pressure and CPU throttling

The default warning opens when the observed Linux host uses more than 90% of total memory, or its swap counters show pages in use. Used memory is `MemTotal` minus `MemAvailable`. The finding reports the measured bytes and memory threshold.

The observer reads the procfs view available to its process. Inside a container that view can represent the host and the current network namespace. It measures the visible CPU quota on cgroup v1 and v2 and reports a warning when the scheduling throttle counter increases. The first sample, a counter reset or a changed quota starts a new baseline. The cgroup v1 reader uses the observed CPU controller membership and mount. [Linux cgroup v1 CPU bandwidth](https://github.com/torvalds/linux/blob/v6.18/Documentation/scheduler/sched-bwc.rst) · [Linux cgroup v2 CPU controller](https://github.com/torvalds/linux/blob/v6.18/Documentation/admin-guide/cgroup-v2.rst)

When Linux exposes Intel core or package thermal throttle counters, the observer checks them at five-second intervals and reports the logical CPU IDs whose counters increased. A package counter can appear under multiple CPUs. The warning lists each CPU once. An absent, reset or newly visible counter needs a comparable sample before it can contribute evidence. [Linux thermal throttle driver](https://github.com/torvalds/linux/blob/v6.18/drivers/thermal/intel/therm_throt.c#L157-L190)

```sh
ROSLENS_RULE_SUITE=host-resources bash fixtures/ws_m1_rules/run.sh jazzy \
  rmw_fastrtps_cpp rmw_cyclonedds_cpp
ROSLENS_RULE_SUITE=host-throttle bash fixtures/ws_m1_rules/run.sh jazzy \
  rmw_fastrtps_cpp rmw_cyclonedds_cpp
```

[Memory, swap and cgroup counter tests](../../packages/lens-core/tests/test_host_pressure.py) · [Thermal counter tests](../../packages/lens-core/tests/test_thermal_pressure.py)

The isolated Jazzy verification matched procfs memory totals and observed live CPU, swap, load and loopback counters through both the one-shot and live ROS entry points. Both Fast DDS and Cyclone DDS passed. [Live verifier](../../fixtures/ws_m1_rules/verify_host_resources.py)

In each Jazzy middleware run, a bounded synthetic workload caused 10 newly throttled periods at the visible two-core quota. The live rule reported the cgroup evidence and the counter delta returned to zero after the workers exited.

Cgroup v1 mount and membership resolution and the Intel thermal counters were verified with generated procfs and sysfs fixtures through the production reader and rule. This runner exposes cgroup v2 and no Intel thermal throttle counters. Native v1 and physical thermal-event validation remain pending.
