# Recorded M0 graph snapshots

These captures came from the healthy demo and QOS-001 fault on Jazzy with
Fast DDS in an isolated Docker network. Endpoint GIDs were pseudonymized
with SHA-256 truncated to their original length.

Replay the fixtures with the ROS-free harness.

```sh
uv run --locked python -m lens_core.rules fixtures/snapshots/jazzy-fastrtps-healthy.json
uv run --locked python -m lens_core.rules fixtures/snapshots/jazzy-fastrtps-qos_001.json
```

The healthy run returns an empty list. The fault run returns one QOS-001
error for `/fixture_qos` with the publisher and subscriber profiles.

Record fresh snapshots from all four scenarios and both DDS implementations
with the Docker integration runner.

```sh
ROSLENS_SNAPSHOT_DIR=artifacts/snapshots make integration ROS_DISTRO=jazzy
```
