#!/usr/bin/env bash
set -eo pipefail
test "${ROSLENS_EXPECTED_DISTRO:?}" = "${ROS_DISTRO:?}"
test "$(ls /sys/class/net)" = lo
source "/opt/ros/$ROS_DISTRO/setup.bash"
if [[ "$ROS_DISTRO" == humble ]]; then
  export ROS_LOCALHOST_ONLY=1
else
  export ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
fi
export PYTHONDONTWRITEBYTECODE=1 RMW_IMPLEMENTATION=rmw_cyclonedds_cpp ROS_DOMAIN_ID=91

work=$(mktemp -d)
cd "$work"
cp -r /fixture/overlay/src .
packages=(launch_sample_py launch_sample_cpp)
/fixture/ruff check --isolated --select E,F src /fixture/negative/src
ament_flake8 src /fixture/negative/src
ament_cpplint --filters=-legal/copyright src/launch_sample_cpp/src
ament_lint_cmake src/launch_sample_cpp/CMakeLists.txt src/launch_sample_cpp/test/install_layout.cmake
colcon build --executor sequential --packages-select "${packages[@]}" \
  --cmake-args -DBUILD_TESTING=ON '-DCMAKE_CXX_FLAGS=-Wall -Wextra -Wpedantic -Werror'
source "$work/install/setup.bash"
colcon test --executor sequential --packages-select "${packages[@]}"
colcon test-result --all --verbose | tee test-results.txt
grep -Eq '^build/launch_sample_py/pytest.xml: [2-9][0-9]* tests, 0 errors, 0 failures, 0 skipped$' \
  test-results.txt
grep -Eq '^build/launch_sample_cpp/.*: [1-9][0-9]* tests?, 0 errors, 0 failures, 0 skipped$' \
  test-results.txt
python3 -m pytest -q src/launch_sample_cpp/test/test_pulse_cpp_launch.py
if python3 -m pytest -q /fixture/negative/src/launch_sample_py/test/test_absent_launch.py \
  -o cache_dir="$work/.negative-pytest-cache" > negative-test.log 2>&1; then
  echo 'The nonexistent executable should fail launch testing' >&2
  exit 1
fi
if ! grep -F "executable 'absent' not found" negative-test.log; then
  cat negative-test.log >&2
  exit 1
fi
