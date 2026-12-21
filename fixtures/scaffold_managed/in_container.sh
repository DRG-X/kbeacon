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
export ROS_DOMAIN_ID=92 RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
export CMAKE_BUILD_PARALLEL_LEVEL=2 PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH="/fixture/python${PYTHONPATH:+:$PYTHONPATH}"

work=$(mktemp -d)
cd "$work"
cp -r /fixture/overlay/src .
case "${ROSLENS_SCAFFOLD_SUITE:-managed}" in
  managed) packages=(managed_py managed_cpp composed_cpp) ;;
  services) packages=(ready_server_py ready_client_py ready_server_cpp ready_client_cpp) ;;
  actions) packages=(fib_server_py fib_client_py fib_server_cpp fib_client_cpp) ;;
  *) echo 'Unsupported scaffold suite' >&2; exit 2 ;;
esac
{
  /fixture/ruff check --isolated --select E,F src
  ament_flake8 src
  for package in "${packages[@]}"; do
    if [[ -f "src/$package/CMakeLists.txt" ]]; then
      ament_cpplint --filters=-legal/copyright "src/$package/src"
      ament_lint_cmake "src/$package/CMakeLists.txt" "src/$package/test/install_layout.cmake"
    fi
  done
  colcon --log-base "$work/log" build --executor sequential --packages-select "${packages[@]}" \
    --cmake-args -DBUILD_TESTING=ON '-DCMAKE_CXX_FLAGS=-Wall -Wextra -Wpedantic -Werror'
  colcon --log-base "$work/log" test --executor sequential --packages-select "${packages[@]}"
  colcon test-result --all --verbose | tee "$work/results.txt"
  for package in "${packages[@]}"; do
    grep -Eq "^build/$package/.*: [1-9][0-9]* tests?, 0 errors, 0 failures, 0 skipped$" \
      "$work/results.txt"
  done
} >&2
source "$work/install/setup.bash"

pids=()
cleanup() {
  local result=$?
  if (("${#pids[@]}")); then
    kill -INT "${pids[@]}" 2>/dev/null || true
  fi
  if ((result != 0)); then
    for package in "${packages[@]}"; do
      [[ ! -f "$package.log" ]] || tail -n 30 -- "$package.log" >&2
    done
  fi
}
trap cleanup EXIT
for package in "${packages[@]}"; do
  ros2 launch "$package" "$package.launch.py" >"$package.log" 2>&1 &
  pids+=("$!")
done
python3 /fixture/smoke.py "$work/snapshot.json"
kill -0 "${pids[@]}"
cat "$work/snapshot.json"
