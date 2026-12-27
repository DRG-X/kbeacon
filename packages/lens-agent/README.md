# RosLens agent

Source ROS 2 and the colcon overlay containing `lens_agent`, then start the
live observer. Its stdout is newline-delimited JSON using the shared
`Snapshot` contract.

```sh
ros2 run lens_agent live --source-id local
```

The default discovery window is three seconds. The default snapshot interval
is one second. Use `--discovery-seconds` and `--interval` to override them.
Interval values must be at least one second. `python -m lens_agent.live`
accepts the same arguments when the ROS package is importable.

Pass `--control-stdin` to provide JSON commands, one per input line. Subsequent
snapshots carry the requested sampling mode or refreshed parameters.

```jsonl
{"type":"set_monitor_mode","topic":"/scan","mode":"header_latency"}
{"type":"set_monitor_mode","topic":"/odom","mode":"field_sample","fields":["pose.pose.position.x"]}
{"type":"fetch_params","node":"/controller"}
```

## Collection limits

- Discovery tracks ROS nodes, topic endpoints, services and actions. The
  observer excludes its own node and endpoints. Each poll queries the live graph
  and normalizes matching endpoint QoS values through a bounded cache. Each
  snapshot owns its QoS objects.
- Standard topic monitoring receives serialized data and reports approximate
  1-, 10- and 60-second windows using quarter-second buckets. Heavy message
  types start on demand. Header sampling runs at up to 10 Hz. Echo returns
  at most two samples per topic per snapshot, with large messages summarized.
- Graph subscriptions request best-effort and volatile delivery. The
  observer can request transient-local delivery for known latched topics
  when every currently discovered publisher offers it. When these publishers
  all offer reliable delivery, the observer requests reliable delivery for
  historical samples, which Fast DDS otherwise omitted in the fixture.
- TF records recent observed timestamp ranges and the latest valid pose for
  each frame. A dynamic topic uses measured simulated time when its
  publishers agree on `use_sim_time`. Historical interpolation requires
  additional sample data.
- Node inspection uses read-only services with at most four active calls and
  a two-second timeout per call. Credential-like parameter names have their
  values redacted. PID and resource values depend on a unique same-user local
  process candidate.
- The observer reports its resource and ingress measurements. It can demote
  nonessential sampled topics when a budget is exceeded. CPU pressure alone
  preserves LaserScan monitoring. Memory or bandwidth overload can still
  demote a scan. It can sample up to
  128 topics concurrently, prioritized by collector and explicit selection.
- Linux host metrics use the available procfs view for CPU, memory, swap, load
  and per-interface byte counters. Interface counters are cumulative and scoped
  to the observed network namespace. Inside a container, memory counters can
  describe the wider host.

Doctor and the dashboard Settings show the default live limits of 5% of one
CPU core, 150 MB resident memory and 20 MB/s received data. Measuring a topic
requires receiving its messages.

## Isolated ROS integration

Use `make integration ROS_DISTRO=jazzy` to prepare the pinned test image.
Stage the core requirements for the image's Python ABI. The commands below
use Jazzy on an x86-64 Docker host.

```sh
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
uv export --locked --package lens-core --no-dev --no-emit-workspace \
  --output-file "$stage/core-requirements.txt"
uv pip install --require-hashes --only-binary :all: \
  --python-version 3.12 --python-platform x86_64-manylinux_2_28 \
  --target "$stage/python" -r "$stage/core-requirements.txt"
docker run --rm --network none --cpus 2 --memory 2g \
  --mount "type=bind,source=$PWD,target=/repo,readonly" \
  --mount "type=bind,source=$stage/python,target=/python,readonly" \
  roslens-m0-jazzy:test bash /repo/packages/lens-agent/tests/check-live.sh \
  rmw_fastrtps_cpp rmw_cyclonedds_cpp
```

Use Python 3.10 with Humble and 3.14 with Lyrical. The fixture publishes
synthetic data inside the network-disabled container and exercises the
live JSONL entry point, its controls, and the rules on observed snapshots. It
also checks that replacing a publisher appears at the next graph capture
after ROS discovery, and that changing a returned QoS object leaves later
captures independent.

Sampling callbacks use a reentrant ROS callback group on the observer's
single-threaded executor. Callback execution stays serial. The observer
integration fixture passed on all three supported distros under both Fast DDS
and Cyclone DDS with this group. [Callback group API](https://github.com/ros2/rclpy/blob/f4737a084c8ea4143cf0fdfe6565f327dae940d0/rclpy/rclpy/callback_groups.py) · [Executor implementation](https://github.com/ros2/rclpy/blob/f4737a084c8ea4143cf0fdfe6565f327dae940d0/rclpy/rclpy/executors.py)

On Jazzy, a local comparison used eight synthetic nodes, 97 topics, 200 visible
endpoints and 96 observer subscriptions. Each version captured six alternating
batches of 30 snapshots in the same ROS process. Snapshot evidence matched apart
from capture time. Median process CPU per graph capture fell from 10.00 to
9.24 ms on Fast DDS and from 11.51 to 10.63 ms on Cyclone DDS. The complete Nav2
resource profile has separate acceptance criteria. [Baseline](https://github.com/DRG-X/roslens/commit/2978669)

```sh
ROSLENS_RULE_SUITE=graph-cpu bash fixtures/ws_m1_rules/run.sh jazzy \
  rmw_fastrtps_cpp rmw_cyclonedds_cpp
```

The graph observer uses the public `Node` polling methods across supported ROS
releases. The pinned `rclpy` node and graph bindings expose queries for
endpoint identity and QoS. The later `wait_for_node` method polls node names.
[Humble rclpy](https://github.com/ros2/rclpy/tree/c97687783d334423d67ab8a54d8de67970b15df9/rclpy) · [Jazzy rclpy](https://github.com/ros2/rclpy/tree/f4737a084c8ea4143cf0fdfe6565f327dae940d0/rclpy) · [Lyrical rclpy](https://github.com/ros2/rclpy/tree/372b610c9a47703d1ef558c12c52f001bdaa97df/rclpy)
