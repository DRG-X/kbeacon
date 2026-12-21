#!/usr/bin/env bash
set -eo pipefail

source "/opt/ros/${ROS_DISTRO:?ROS container required}/setup.bash"
if [[ "$ROS_DISTRO" == humble ]]; then
  export ROS_LOCALHOST_ONLY=1
else
  export ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
fi
export ROS_DOMAIN_ID=63
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH="/python:/repo/packages/lens-core/src${PYTHONPATH:+:$PYTHONPATH}"

work=$(mktemp -d)
pids=()
stop_nodes() {
  if (( ${#pids[@]} )); then
    kill "${pids[@]}" 2>/dev/null || true
    wait "${pids[@]}" 2>/dev/null || true
    pids=()
  fi
}
cleanup() {
  stop_nodes
  rm -rf -- "$work"
}
trap cleanup EXIT
cd -- "$work"
CMAKE_BUILD_PARALLEL_LEVEL=2 colcon build --executor sequential \
  --base-paths /repo/fixtures/ws_faults /repo/packages/lens-agent \
  --event-handlers console_direct+
source "$work/install/setup.bash"

capture() {
  local scenario=$1
  shift
  local program
  for program in "$@"; do
    "$program" >"$work/$scenario-node-${#pids[@]}.log" 2>&1 &
    pids+=("$!")
  done
  local snapshot="$work/$scenario.json"
  # A late-joining observer needs time for discovery after the fixture starts.
  # Dynamic TF also needs more than one sample after discovery.
  if ! ros2 run lens_agent snapshot --source-id "$scenario" --output "$snapshot" \
    --discovery-seconds 8 \
    || ! kill -0 "${pids[@]}" \
    || ! python3 /repo/fixtures/verify-m0.py "$scenario" "$snapshot"; then
    cat "$work/$scenario-node-"*.log >&2
    return 1
  fi
  stop_nodes
  if [[ -d /snapshots ]]; then
    local rmw=${RMW_IMPLEMENTATION#rmw_}
    local destination="/snapshots/$ROS_DISTRO/${rmw%_cpp}"
    mkdir -p -- "$destination"
    cp -- "$snapshot" "$destination/$scenario.json"
  fi
}

demo_lib="$(ros2 pkg prefix demo_nodes_cpp)/lib/demo_nodes_cpp"
for rmw in rmw_fastrtps_cpp rmw_cyclonedds_cpp; do
  export RMW_IMPLEMENTATION=$rmw
  echo "Checking $ROS_DISTRO / $rmw"
  PYTHONPATH="/repo/packages/lens-agent:$PYTHONPATH" \
    python3 /repo/packages/lens-agent/spikes/probe_graph_api.py
  PYTHONPATH="/repo/packages/lens-agent:$PYTHONPATH" \
    python3 /repo/packages/lens-agent/tests/verify-graph-cache.py
  PYTHONPATH="/repo/packages/lens-agent:$PYTHONPATH" \
    python3 /repo/packages/lens-agent/tests/verify-sample-pump.py
  capture healthy "$demo_lib/talker" "$demo_lib/listener"
  for scenario in qos_001 graph_001 tf_003; do
    package="roslens_fixture_$scenario"
    capture "$scenario" "$work/install/$package/lib/$package/fault"
  done
  PYTHONPATH="/repo/packages/lens-server/src:$PYTHONPATH" \
    python3 /repo/fixtures/ws_m1_rules/verify_clock_jump.py
  python3 /repo/fixtures/ws_param_batches/verify.py
  python3 /repo/fixtures/ws_param_explicit/verify.py
done

if [[ "$ROS_DISTRO" == jazzy ]]; then
  bash /repo/fixtures/ws_launch_executables/verify_declarative.sh
fi
