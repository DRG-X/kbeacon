#!/usr/bin/env bash
set -euo pipefail

distro=${1:-jazzy}
case "$distro" in
  humble)
    python_version=3.10
    digest=a18afd4a42ad603579d03b9012385dfeaf2e848423f0a6c41699766e7849c86c
    ;;
  jazzy)
    python_version=3.12
    digest=5147d3ae250ce754afd399f6bfec15b33dd4e473ca357e30432a3182031bfad6
    ;;
  lyrical)
    python_version=3.14
    digest=c69a7a39142b0a19c8cc5e80a35e9087e2ae46080dfa0a59961ff72287fdc5f6
    ;;
  *)
    echo "Unsupported ROS 2 distro: $distro (use humble, jazzy or lyrical)" >&2
    exit 2
    ;;
esac

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
image="roslens-m0-${distro}:test"
docker build --build-arg "ROS_IMAGE=ros:$distro-ros-base@sha256:$digest" \
  --file "$root/docker/m0.Dockerfile" --tag "$image" "$root/docker"

# Resolve the ROS container's Python ABI from the project lock via the host's trusted
# HTTPS connection. The ROS run itself has neither package-index nor network access.
case "$(docker info --format '{{.Architecture}}')" in
  x86_64|amd64) arch=x86_64 ;;
  aarch64|arm64) arch=aarch64 ;;
  *) echo "ROS integration supports x86_64 and aarch64 Docker hosts" >&2; exit 2 ;;
esac
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
(
  cd -- "$root"
  uv export --locked --package lens-core --no-dev --no-emit-workspace \
    --output-file "$stage/core-requirements.txt" >/dev/null
)
uv pip install --require-hashes --only-binary :all: \
  --python-version "$python_version" --python-platform "$arch-manylinux_2_28" \
  --target "$stage/python" -r "$stage/core-requirements.txt"

runtime_options=()
if [[ -n "${ROSLENS_SNAPSHOT_DIR:-}" ]]; then
  mkdir -p -- "$ROSLENS_SNAPSHOT_DIR"
  snapshot_dir=$(cd -- "$ROSLENS_SNAPSHOT_DIR" && pwd)
  runtime_options+=(--mount "type=bind,source=$snapshot_dir,target=/snapshots")
fi

docker run --rm --network none --cpus 2 --memory 2g \
  --mount "type=bind,source=$root,target=/repo,readonly" \
  --mount "type=bind,source=$stage/python,target=/python,readonly" \
  "${runtime_options[@]}" "$image" bash /repo/fixtures/test-m0.sh
