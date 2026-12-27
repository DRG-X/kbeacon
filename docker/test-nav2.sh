#!/usr/bin/env bash
# Validate the headless Jazzy navigation fixture in an isolated ROS domain.
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
image=roslens-nav2-jazzy:test
if [[ "${ROSLENS_NAV2_USE_LOCAL_IMAGE:-0}" != 1 ]]; then
  docker build -f "$root/docker/nav2.Dockerfile" -t "$image" "$root/docker"
fi
image_id=$(docker image inspect --format '{{.Id}}' "$image")
printf 'Nav2 image %s\n' "$image_id"
case "$(docker info --format '{{.Architecture}}')" in
  x86_64|amd64) arch=x86_64 ;;
  aarch64|arm64) arch=aarch64 ;;
  *) echo 'Nav2 verification needs an x86-64 or ARM64 Docker host' >&2; exit 2 ;;
esac
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
(
  cd "$root"
  uv export --locked --package lens-core --no-dev --no-emit-workspace \
    --output-file "$stage/core.txt" >/dev/null
)
uv pip install --require-hashes --only-binary :all: --python-version 3.12 \
  --python-platform "$arch-manylinux_2_28" --target "$stage/python" -r "$stage/core.txt"
cpus=$(docker info --format '{{.NCPU}}')
if ((cpus > 4)); then cpus=4; fi
run_options=()
if [[ -n ${KBEACON_NAV2_CIDFILE:-} ]]; then
  run_options+=(--cidfile "$KBEACON_NAV2_CIDFILE")
fi
docker run --rm "${run_options[@]}" --pull never --network none --cpus "$cpus" --memory 8g --shm-size=512m \
  --mount "type=bind,source=$root,target=/repo,readonly" \
  --mount "type=bind,source=$stage/python,target=/python,readonly" "$image_id" bash -ec '
    source /opt/ros/jazzy/setup.bash
    export ROS_DOMAIN_ID=56 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST RMW_IMPLEMENTATION=rmw_cyclonedds_cpp
    export LIBGL_ALWAYS_SOFTWARE=1 LP_NUM_THREADS=2
    export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="/python:/repo/packages/lens-core/src:/repo/packages/lens-agent:/repo/packages/lens-server/src${PYTHONPATH:+:$PYTHONPATH}"
    python3 /repo/fixtures/nav2/verify.py "$@"
  ' nav2-verification "$@"
