#!/usr/bin/env bash
# Build the reviewed interface package and test the installed generated types.
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
cd "$root"
distro=${1:-jazzy}
case "$distro" in
  humble|jazzy|lyrical) ;;
  *) echo 'Use humble, jazzy, or lyrical' >&2; exit 2 ;;
esac
image=$(docker image inspect --format '{{.Id}}' "roslens-m0-$distro:test")
stage=$(mktemp -d)
container="roslens-interfaces-${stage##*.}"
cleanup() {
  docker rm --force "$container" >/dev/null 2>&1 || true
  rm -rf -- "$stage"
}
trap cleanup EXIT
uv run --locked python fixtures/scaffold_interfaces/prepare.py "$stage/overlay"
cp -r fixtures/scaffold_interfaces/{in_container.sh,consumer} "$stage/"
printf 'Testing %s at local image %s\n' "$distro" "$image"
timeout --kill-after=15s 210s docker run --name "$container" --rm --pull never \
  --network none --read-only --init --cap-drop=ALL --security-opt=no-new-privileges \
  --cpus=2 --memory=2g --memory-swap=2g --pids-limit=192 --user "$(id -u):$(id -g)" \
  --tmpfs /tmp:rw,exec,nodev,nosuid,size=768m --env HOME=/tmp --env ROSLENS_EXPECTED_DISTRO="$distro" \
  --mount "type=bind,source=$stage,target=/fixture,readonly" "$image" \
  bash /fixture/in_container.sh
