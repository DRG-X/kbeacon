#!/usr/bin/env bash
set -eo pipefail
if [[ -z "${ROS_DISTRO:-}" || "$ROS_DISTRO" != "${ROSLENS_EXPECTED_DISTRO:-}" ]]; then
  echo 'The fixture image must provide the requested ROS distribution' >&2
  exit 2
fi
python3 - <<'PY'
from socket import if_nameindex

if {name for _, name in if_nameindex()} != {"lo"}:
    raise SystemExit("Run this fixture inside a network-disabled container")
PY
source "/opt/ros/$ROS_DISTRO/setup.bash"
if [[ "$ROS_DISTRO" == humble ]]; then
  export ROS_LOCALHOST_ONLY=1
else
  export ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
fi
export ROS_DOMAIN_ID=91 RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
export CMAKE_BUILD_PARALLEL_LEVEL=2 PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH="/fixture/python${PYTHONPATH:+:$PYTHONPATH}"

work=$(mktemp -d)
cd "$work"
cp -r /fixture/overlay/src .
packages=(scaffold_py scaffold_cpp)
{
  /fixture/ruff check --isolated --select E,F src /fixture/fragments/src
  ament_flake8 src /fixture/fragments/src
  ament_cpplint --filters=-legal/copyright src/scaffold_cpp/src
  ament_lint_cmake src/scaffold_cpp/CMakeLists.txt src/scaffold_cpp/test/install_layout.cmake
  colcon --log-base "$work/log" build --executor sequential --packages-select "${packages[@]}" \
    --cmake-args -DBUILD_TESTING=ON '-DCMAKE_CXX_FLAGS=-Wall -Wextra -Wpedantic -Werror'
  colcon --log-base "$work/log" test --executor sequential --packages-select "${packages[@]}"
  colcon test-result --all --verbose | tee "$work/test-results.txt"
  for package in "${packages[@]}"; do
    grep -Eq "^build/$package/.*: [1-9][0-9]* tests?, 0 errors, 0 failures, 0 skipped$" \
      "$work/test-results.txt"
  done
} >&2
source "$work/install/setup.bash"

pids=()
cleanup() {
  local result=$?
  if ((${#pids[@]})); then
    kill -INT "${pids[@]}" 2>/dev/null || true
  fi
  if ((result != 0)); then
    for log in "$work"/launch-*.log; do
      [[ ! -f "$log" ]] || tail -n 40 -- "$log" >&2
    done
  fi
}
trap cleanup EXIT
launch() {
  "$@" >"$work/launch-${#pids[@]}.log" 2>&1 &
  pids+=("$!")
}
launch ros2 launch scaffold_py scaffold_py.launch.py
launch ros2 launch scaffold_cpp scaffold_cpp.launch.py
launch ros2 launch /fixture/fragments/src/scaffold_py/launch/scaffold_py.launch.py
launch ros2 run scaffold_cpp scaffold_cpp --ros-args -r __ns:=/params_fragment \
  --params-file /fixture/fragments/src/scaffold_cpp/config/scaffold_cpp.yaml

python3 /fixture/smoke.py "$work/snapshot.json"
kill -0 "${pids[@]}"
ros2 param get /params_fragment/scaffold_cpp period_ms | grep -Fx 'Integer value is: 210' >&2
cat "$work/snapshot.json"
