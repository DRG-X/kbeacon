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
export CMAKE_BUILD_PARALLEL_LEVEL=2 PYTHONDONTWRITEBYTECODE=1
cd "$(mktemp -d)"
package=scaffold_interfaces
cp -r /fixture/overlay/src .
ament_lint_cmake "src/$package/CMakeLists.txt" \
  "src/$package/test/verify_interfaces.cmake" /fixture/consumer/CMakeLists.txt
ament_flake8 /fixture/consumer/verify.py
ament_cpplint --filters=-legal/copyright /fixture/consumer/verify.cpp
colcon build --executor sequential --packages-select "$package" \
  --cmake-args -DBUILD_TESTING=ON '-DCMAKE_CXX_FLAGS=-Wall -Wextra -Wpedantic -Werror'
colcon test --executor sequential --packages-select "$package"
colcon test-result --all --verbose | tee results.txt
grep -Eq "^build/$package/.*: [1-9][0-9]* tests?, 0 errors, 0 failures, 0 skipped$" results.txt
source install/setup.bash
ros2 interface show "$package/msg/StatusSample"
ros2 interface show "$package/srv/GetStatus"
ros2 interface show "$package/action/CollectStatus"
python3 /fixture/consumer/verify.py
cmake -S /fixture/consumer -B consumer-build
cmake --build consumer-build
./consumer-build/verify_interfaces
