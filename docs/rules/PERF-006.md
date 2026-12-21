# PERF-006 · Sustained CPU use by a mapped node

The Linux observer measures process CPU in intervals of about five seconds. The default warning requires more than 90% of one core in every consecutive measured interval for at least 30 seconds. The evidence includes the PID, number of intervals, duration and latest CPU sample.

The observer requires a unique graph name and a same-user process with an explicit ROS name remap. It drops saved history when the mapping changes, the PID is reused, the node disappears, or a sample cannot be read within the interval limit. Process CPU includes all work in the process. It cannot attribute CPU to an individual callback or component without a trace.

Review the mapped process and use callback or executor profiling to find the source of sustained work.

```sh
ROSLENS_RULE_SUITE=cpu-node bash fixtures/ws_m1_rules/run.sh jazzy \
  rmw_fastrtps_cpp rmw_cyclonedds_cpp
```

In a network-isolated Jazzy fixture, the production finding opened after 32.011 s at 100.10% of one core on Fast DDS and 32.010 s at 99.98% on Cyclone DDS. Each run confirmed the exact fixture PID and resolved the same finding after the process returned to idle. The focused tests cover low samples, missing evidence, duplicate graph names, sampling gaps and PID reuse. [Fixture](../../fixtures/ws_m1_rules/verify_node_cpu.py)
