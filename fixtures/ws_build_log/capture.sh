#!/usr/bin/env bash
# Capture isolated real colcon output for the read-only parser.
set -eo pipefail

source "/opt/ros/${ROS_DISTRO:?Source a ROS 2 environment}/setup.bash"
fixture=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
scratch=$(cd "${1:?Select an existing output directory}" && pwd)
cd "$scratch"

for scenario in gcc cmake healthy; do
  options=()
  case "$scenario" in
    gcc) options=(--cmake-args -DROSLENS_FIXTURE_BAD_SOURCE=ON) ;;
    cmake) options=(--cmake-args -DROSLENS_FIXTURE_BAD_CONFIG=ON) ;;
  esac
  status=0
  CMAKE_BUILD_PARALLEL_LEVEL=2 colcon --log-base "$scenario-log" build \
    --executor sequential --base-paths "$fixture/src" --build-base "$scenario-build" \
    --install-base "$scenario-install" --packages-select build_probe \
    --event-handlers console_stderr+ console_start_end+ summary+ \
    "${options[@]}" >"$scenario.console.log" 2>&1 || status=$?
  case "$scenario" in
    healthy) test "$status" -eq 0 ;;
    *) test "$status" -ne 0 ;;
  esac
done
