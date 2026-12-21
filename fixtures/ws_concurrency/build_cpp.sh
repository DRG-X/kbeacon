#!/usr/bin/env bash
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
image=$(docker image inspect --format '{{.Id}}' roslens-m0-jazzy:test)
container="roslens-conc-cpp-$$"
trap 'docker rm --force "$container" >/dev/null 2>&1 || true' EXIT
printf 'Building fixture packages with %s\n' "$image"
timeout --kill-after=15s 180s docker run --name "$container" --rm --pull never \
  --network none --read-only --init --cap-drop=ALL --security-opt=no-new-privileges \
  --cpus=2 --memory=2g --memory-swap=2g --pids-limit=128 --user "$(id -u):$(id -g)" \
  --tmpfs /tmp:rw,exec,nodev,nosuid,size=512m --env HOME=/tmp \
  --mount "type=bind,source=$root,target=/fixture,readonly" "$image" bash -ec '
    source "/opt/ros/$ROS_DISTRO/setup.bash"
    cd /tmp
    colcon build --executor sequential --base-paths /fixture/faulty_cpp /fixture/healthy_cpp \
      --cmake-args -DCMAKE_BUILD_TYPE=Debug
  '
