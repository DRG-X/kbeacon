# CONC-002 · Nested spin or repeated service wait

A registered callback calls a supported ROS spin helper or repeatedly waits for a proven service client in a loop. The callback may tie up an executor thread while waiting for work scheduled on that executor. [ROS callback groups](https://github.com/ros2/ros2_documentation/blob/915f9f5f8d28c98fe42d1e960ee5421f8c1a7bd2/source/ROS-Framework/nodes/Working-with-nodes/Using-callback-groups.rst)

Inspect the callback and its readiness or completion loop. Check service readiness on separate ticks and use the executor to dispatch completion.

A non-loop service readiness check does not trigger the rule. Direct spin helpers and literal loop structure are inspected without evaluating conditions.

Run `lens workspace diagnose fixtures/ws_concurrency` to reproduce the source anchors. [Fault and healthy controls](../../fixtures/ws_concurrency/)
