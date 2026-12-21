#!/usr/bin/env bash
# Capture paired bag traffic and live graph evidence in isolated Jazzy DDS domains.
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
cd "$root"
image=$(docker image inspect --format '{{.Id}}' roslens-m0-jazzy:test)
case "$(docker image inspect --format '{{.Architecture}}' "$image")" in
  amd64) arch=x86_64 ;;
  arm64) arch=aarch64 ;;
  *) echo 'Use an amd64 or arm64 Jazzy fixture image' >&2; exit 2 ;;
esac
stage=$(mktemp -d)
cleanup() {
  docker rm --force "roslens-paired-${stage##*.}" >/dev/null 2>&1 || true
  rm -rf -- "$stage"
}
trap cleanup EXIT
uv export --locked --package lens-core --no-dev --no-emit-workspace \
  --output-file "$stage/core.txt" >/dev/null
uv pip install --require-hashes --only-binary :all: --python-version 3.12 \
  --python-platform "$arch-manylinux_2_28" --target "$stage/python" -r "$stage/core.txt"
cp -r packages/lens-core/src/lens_core packages/lens-agent/lens_agent "$stage/python/"
cp fixtures/bag_replay_parity/capture.py "$stage/"

for scenario in healthy fault; do
  timeout --kill-after=10s 90s docker run --name "roslens-paired-${stage##*.}" \
    --rm --pull never --network none --init --read-only --cap-drop=ALL \
    --security-opt=no-new-privileges --cpus=1 --memory=1g --pids-limit=96 \
    --user "$(id -u):$(id -g)" --tmpfs /tmp:rw,nosuid,nodev,size=128m --env HOME=/tmp \
    --env ROS_DOMAIN_ID=79 --env ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST \
    --env RMW_IMPLEMENTATION=rmw_cyclonedds_cpp --env PYTHONDONTWRITEBYTECODE=1 \
    --mount "type=bind,source=$stage,target=/fixture,readonly" "$image" \
    bash -ec 'export PYTHONPATH=/fixture/python${PYTHONPATH:+:$PYTHONPATH}; exec python3 /fixture/capture.py "$1"' \
    -- "$scenario" >"$stage/$scenario.jsonl"
done
uv run --locked python fixtures/bag_replay_parity/verify.py "$stage"
