#!/usr/bin/env bash
# Compile each evaluated scaffold in its own disposable overlay.
set -eo pipefail
source "/opt/ros/${ROS_DISTRO:?}/setup.bash"
set -u
test "${ROSLENS_EXPECTED_DISTRO:?}" = "$ROS_DISTRO"
test "$(ls /sys/class/net)" = lo

verify_package() (
  local package=$1 directory=$2
  cd "$directory" || return
  mkdir src || return
  cp -r "/fixture/src/$package" src/ || return
  local sources="src/$package"
  if [[ -n "$(find "$sources" -name '*.py' -print -quit)" ]]; then
    /fixture/ruff check --isolated --select E,F "$sources" || return
    ament_flake8 "$sources" || return
  fi
  if [[ -d "$sources/src" ]] && [[ -n "$(find "$sources/src" -name '*.cpp' -print -quit)" ]]; then
    ament_cpplint --filters=-legal/copyright "$sources/src" || return
  fi
  mapfile -d '' -t cmake < <(find "$sources" \( -name CMakeLists.txt -o -name '*.cmake' \) -print0)
  if (( ${#cmake[@]} )); then
    ament_lint_cmake "${cmake[@]}" || return
  fi
  colcon build --executor sequential --packages-select "$package" \
    --cmake-args -DBUILD_TESTING=ON '-DCMAKE_CXX_FLAGS=-Wall -Wextra -Wpedantic -Werror' || return
  colcon test --executor sequential --packages-select "$package" || return
  colcon test-result --all --verbose > results.txt || return
  grep -Eq "^build/$package/.*: [1-9][0-9]* tests?, 0 errors, 0 failures, 0 skipped$" results.txt
)

while IFS= read -r package; do
  if [[ ! "$package" =~ ^[a-z][a-z0-9_]{0,63}$ ]] || [[ ! -f "/fixture/src/$package/package.xml" ]]; then
    echo 'Invalid generated package list' >&2
    exit 2
  fi
  case_directory=$(mktemp -d)
  if verify_package "$package" "$case_directory" > "$case_directory/verification.log" 2>&1; then
    printf '%s\tpass\n' "$package"
  else
    printf '%s\tfail\n' "$package"
    printf '\n%s\n' "$package" >&2
    tail -60 "$case_directory/verification.log" >&2
  fi
  rm -rf -- "$case_directory"
done </fixture/packages.txt
