#!/usr/bin/env bash
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
image=${ROSLENS_DOCTOR_SCALE_IMAGE:-ros:jazzy-ros-base@sha256:5147d3ae250ce754afd399f6bfec15b33dd4e473ca357e30432a3182031bfad6}
case "$(docker info --format '{{.Architecture}}')" in
  x86_64|amd64) arch=x86_64 ;;
  aarch64|arm64) arch=aarch64 ;;
  *) echo 'This verification needs an x86-64 or ARM64 Docker host' >&2; exit 2 ;;
esac
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
cd "$root"
npm run build --prefix packages/web
for package in lens-core lens-server roslens; do
  uv build --package "$package" --wheel --out-dir "$stage/wheels"
done
uv export --locked --package roslens --no-dev --no-emit-workspace \
  --output-file "$stage/runtime.txt" >/dev/null
uv pip install --require-hashes --only-binary :all: --python-version 3.12 \
  --python-platform "$arch-manylinux_2_28" --target "$stage/python" -r "$stage/runtime.txt"
uv pip install --no-deps --no-index --target "$stage/python" "$stage/wheels/"*.whl
docker run --rm --pull never --network none --cpus 2 --memory 2g \
  --mount "type=bind,source=$root,target=/repo,readonly" \
  --mount "type=bind,source=$stage/python,target=/python,readonly" \
  "$image" bash -ec '
    source /opt/ros/jazzy/setup.bash
    export ROS_DOMAIN_ID=68 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
    export RMW_IMPLEMENTATION="$1" PYTHONDONTWRITEBYTECODE=1
    export PYTHONPATH="/python${PYTHONPATH:+:$PYTHONPATH}"
    python3 /repo/fixtures/doctor_scale/verify.py
  ' doctor-scale "${1:-rmw_fastrtps_cpp}"
