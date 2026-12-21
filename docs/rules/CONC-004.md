# CONC-004 · Unsynchronized state across callback groups

Callbacks assigned to distinct groups and a resolved multi-threaded executor access a direct member and at least one callback writes it. The finding identifies a possible race using source structure. [ROS callback groups](https://github.com/ros2/ros2_documentation/blob/915f9f5f8d28c98fe42d1e960ee5421f8c1a7bd2/source/ROS-Framework/nodes/Working-with-nodes/Using-callback-groups.rst)

Review the two callback groups and all synchronization around the named member. Protect each access with the same mutex or put the shared state behind a single owner.

Python excludes accesses inside context managers and callbacks with visible acquire or release calls. C++ excludes callback bodies with recognizable RAII or manual lock calls, and checks explicit this-member access. This heuristic does not prove thread safety.

Run `lens workspace diagnose fixtures/ws_concurrency` to reproduce the source anchors. [Fault and healthy controls](../../fixtures/ws_concurrency/)
