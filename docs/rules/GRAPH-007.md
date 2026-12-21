# GRAPH-007 · Node parameter service repeatedly times out

A node remains in discovery while its parameter service requests time out consecutively. The default threshold is three. The observation suggests the node may be stalled.

The counter measures requests that the observer submitted and waited two seconds for. The observer clears the streak when it loses discovery evidence for the node's parameter services.

Inspect process state, recent errors and executor callbacks serving parameter requests.

Run `ros2 node info <node>` to inspect the relevant ROS graph or timing details.

On Jazzy, the isolated timing fixture exercised the full three-timeout sequence and confirmed recovery on both supported middleware implementations. [Timing evidence](../../fixtures/ws_m1_rules/TIMING.md)

[ROS 2 reference](https://docs.ros.org/en/jazzy/Concepts/Basic/About-Parameters.html)
