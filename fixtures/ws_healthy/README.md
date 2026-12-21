# Healthy ROS 2 fixture

The integration image installs the official `demo_nodes_cpp` package for its ROS
distribution. The packaged talker and listener run on `/chatter` with
compatible QoS in an isolated loopback domain. The recorder must observe both
endpoints, and QOS-001 must stay silent. The Nav2 baseline belongs to M1.
