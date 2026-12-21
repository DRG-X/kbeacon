# ROS 2 graph recorder APIs

The one-shot recorder uses the installed `rclpy` node and public discovery
APIs from `lens-agent`. It reads names and namespaces, obtains publisher
and subscriber metadata by topic, and enumerates service and client
interfaces by node. Action server and client discovery comes from
`rclpy.action.graph`. The selected middleware comes from
`rclpy.utilities.get_rmw_implementation_identifier()`, and the actual domain
ID comes from `Context.get_domain_id()`.

`TopicEndpointInfo` provides a node name and namespace, topic type,
GID and QoS profile. The recorder serializes GIDs as hex and converts QoS
durations to milliseconds. Default and infinite durations are represented
as null. Discovery APIs are eventually consistent, so a node that disappears
while its interfaces are being fetched can be absent from that snapshot.
Repeated fully qualified node names are retained when the middleware reports
them. Topic endpoint metadata identifies the name but cannot reliably assign
an endpoint to one of several nodes with that name.

## Passive observation

The graph node is `/_lens_agent`. The constructor disables `/rosout` and the
parameter services. The type description service, present in Jazzy and
Lyrical, is disabled by the `start_type_description_service` parameter
override. Older and current inspected `rclpy` versions unconditionally
initialize the parameter event publisher even when parameter services are
off. The observer supplies an inert sink through the public
`create_publisher()` factory for that initialization and rejects other
publisher and service creation. The API spike verifies that the observer
exposes no publisher or service and that its subscription metadata is
observable by the graph API. The recorder excludes its own subscriptions
and identity from the captured graph.

The M0 recorder samples dynamic `/tf` using best-effort, volatile
subscription QoS. It measures per-frame arrival frequency and compares
the last transform stamp against the container wall clock. This supports
the M0 wall-clock stale transform fixture. Mixed ROS time and wall time,
static transform history, clock source inference, and longitudinal
monitoring require the corresponding M1 collectors.

## Sources and verification

- Jazzy `rclpy` 7.1.13 installed in the pinned Jazzy ROS base image
  (`7.1.13-1noble.20261105.084753`), including the node, context, action
  graph, QoS, and endpoint modules. [Upstream tag](https://github.com/ros2/rclpy/tree/521012e60ba21319ef29141f8f521a0e072fe652/rclpy/rclpy)
- Humble public node methods, constructor and action graph checked against
  upstream. [Humble source](https://github.com/ros2/rclpy/tree/c97687783d334423d67ab8a54d8de67970b15df9/rclpy/rclpy)
- Lyrical public node methods, constructor and action graph checked against
  upstream. [Lyrical source](https://github.com/ros2/rclpy/tree/372b610c9a47703d1ef558c12c52f001bdaa97df/rclpy/rclpy)
- Run `bash docker/test-m0.sh jazzy` to exercise the API spike and recorder
  on real Fast DDS and Cyclone DDS fixture graphs with the container
  network disabled. Substitute `humble` or `lyrical` for the other images.
