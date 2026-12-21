# GRAPH-009 · Action client has no matching server

An observed action client has no server on its resolved name, or the reported server types do not include the requested interface. A server with an unknown interface type is insufficient evidence of a mismatch.

Inspect the name and interface with `ros2 action list --show-types`, then check the launch configuration or remappings. [ROS 2 actions](https://docs.ros.org/en/jazzy/Concepts/Basic/About-Actions.html)

The live fixture observes the action client without a server, starts a matching LookupTransform server and confirms that the finding clears. The client also confirms server readiness. Both Jazzy Fast DDS and Cyclone DDS passed. [Live verification](../CI.md#live-rule-matrix)
