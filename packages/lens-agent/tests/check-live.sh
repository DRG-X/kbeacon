#!/usr/bin/env bash
set -eo pipefail

source "/opt/ros/${ROS_DISTRO:?ROS container required}/setup.bash"
if [[ "$ROS_DISTRO" == humble ]]; then
  export ROS_LOCALHOST_ONLY=1
else
  export ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
fi
export ROS_DOMAIN_ID=64
export PYTHONDONTWRITEBYTECODE=1

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd)
export PYTHONPATH="/python:$root/packages/lens-core/src:$root/packages/lens-agent${PYTHONPATH:+:$PYTHONPATH}"
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cd -- "$work"
CMAKE_BUILD_PARALLEL_LEVEL=2 colcon build --executor sequential --base-paths "$root/packages/lens-agent/tests/fixture"
for rmw in "${@:-rmw_fastrtps_cpp}"; do
  RMW_IMPLEMENTATION="$rmw" python3 "$root/packages/lens-agent/tests/verify-graph-cache.py"
  RMW_IMPLEMENTATION="$rmw" python3 "$root/packages/lens-agent/tests/verify-live.py" \
    "$work/install/roslens_live_fixture/lib/roslens_live_fixture/live_fixture"
done
