# CONC-003 · Blocking operation in a callback

A registered callback uses a recognized blocking operation such as a sleep, synchronous file access, a network request or a GUI wait. Time spent blocked delays other callbacks sharing the executor. [ROS callback groups](https://github.com/ros2/ros2_documentation/blob/915f9f5f8d28c98fe42d1e960ee5421f8c1a7bd2/source/ROS-Framework/nodes/Working-with-nodes/Using-callback-groups.rst)

Measure how long the reported operation holds the callback thread. Move the operation to a worker and pass results back through a queue or completion callback.

The check uses a bounded set of proven API calls. It does not infer whether arbitrary application functions block.

Run `lens workspace diagnose fixtures/ws_concurrency` to reproduce the source anchors. [Fault and healthy controls](../../fixtures/ws_concurrency/)
