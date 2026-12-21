#!/usr/bin/env bash
# Build and start generated packages against an installed local ROS test image.
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
cd "$root"
distro=${1:-jazzy}
suite=${2:-managed}
case "$suite" in
  managed|services|actions) ;;
  *) echo 'Use managed, services or actions' >&2; exit 2 ;;
esac
fixture="fixtures/scaffold_$suite"
case "$distro" in
  humble) python_version=3.10 ;;
  jazzy) python_version=3.12 ;;
  lyrical) python_version=3.14 ;;
  *) echo 'Use humble, jazzy, or lyrical' >&2; exit 2 ;;
esac
image=$(docker image inspect --format '{{.Id}}' "roslens-m0-$distro:test")
case "$(docker image inspect --format '{{.Architecture}}' "$image")" in
  amd64) arch=x86_64 ;;
  arm64) arch=aarch64 ;;
  *) echo 'Use an amd64 or arm64 ROS image' >&2; exit 2 ;;
esac
stage=$(mktemp -d)
container="roslens-$suite-${stage##*.}"
cleanup() {
  docker rm --force "$container" >/dev/null 2>&1 || true
  rm -rf -- "$stage"
}
trap cleanup EXIT
uv run --locked python "$fixture/prepare.py" "$stage/overlay"
uv export --locked --package lens-core --no-dev --no-emit-workspace \
  --output-file "$stage/core.txt" >/dev/null
uv pip install --require-hashes --only-binary :all: --python-version "$python_version" \
  --python-platform "$arch-manylinux_2_28" --target "$stage/python" -r "$stage/core.txt"
cp -r packages/lens-core/src/lens_core packages/lens-agent/lens_agent "$stage/python/"
cp fixtures/scaffold_managed/in_container.sh "$fixture/smoke.py" "$stage/"
cp "$(uv run --locked which ruff)" "$stage/ruff"

printf 'Testing %s at local image %s\n' "$distro" "$image"
timeout --kill-after=15s 210s docker run --name "$container" --rm --pull never \
  --network none --read-only --init --cap-drop=ALL --security-opt=no-new-privileges \
  --cpus=2 --memory=2g --memory-swap=2g --pids-limit=192 --user "$(id -u):$(id -g)" \
  --tmpfs /tmp:rw,exec,nodev,nosuid,size=768m --env HOME=/tmp --env ROSLENS_EXPECTED_DISTRO="$distro" \
  --env ROSLENS_SCAFFOLD_SUITE="$suite" \
  --mount "type=bind,source=$stage,target=/fixture,readonly" "$image" \
  bash /fixture/in_container.sh >"$stage/snapshot.json"
uv run --locked lens doctor --snapshot "$stage/snapshot.json" --fail-on error
uv run --locked python fixtures/scaffold_managed/verify_join.py \
  "$suite" "$stage/overlay" "$stage/snapshot.json"
