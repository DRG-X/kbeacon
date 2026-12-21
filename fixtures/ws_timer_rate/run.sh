#!/usr/bin/env bash
set -euo pipefail

root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
output=$(cd -- "${1:?Select an existing fixture output directory}" && pwd)
image=$(docker image inspect --format '{{.Id}}' roslens-m0-jazzy:test)
case "$(docker info --format '{{.Architecture}}')" in
  x86_64|amd64) arch=x86_64 ;;
  aarch64|arm64) arch=aarch64 ;;
  *) echo 'Expected an x86-64 or ARM64 Docker host' >&2; exit 2 ;;
esac
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
cd "$root"
uv export --locked --package lens-core --no-dev --no-emit-workspace \
  --output-file "$stage/requirements.txt" >/dev/null
uv pip install --require-hashes --only-binary :all: --python-version 3.12 \
  --python-platform "$arch-manylinux_2_28" --target "$stage/python" -r "$stage/requirements.txt"

docker run --rm --pull never --network none --cpus 2 --memory 2g \
  --mount "type=bind,source=$root,target=/repo,readonly" \
  --mount "type=bind,source=$stage/python,target=/python,readonly" \
  --mount "type=bind,source=$output,target=/capture" "$image" bash -e -o pipefail -c '
    source /opt/ros/jazzy/setup.bash
    export ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST PYTHONDONTWRITEBYTECODE=1 ROS_DOMAIN_ID=80
    export PYTHONPATH="/python:/repo/packages/lens-core/src:/repo/packages/lens-agent${PYTHONPATH:+:$PYTHONPATH}"
    for rmw in rmw_fastrtps_cpp rmw_cyclonedds_cpp; do
      export RMW_IMPLEMENTATION="$rmw"
      for scenario in healthy fault; do
        export ROS_DOMAIN_ID=$((ROS_DOMAIN_ID + 1))
        python3 /repo/fixtures/ws_timer_rate/timer_rate_probe/speaker.py "$scenario" &
        speaker=$!
        trap '\''kill -TERM "$speaker" 2>/dev/null || true; wait "$speaker" 2>/dev/null || true'\'' EXIT
        status=0
        timeout --signal=INT --kill-after=5s 13s python3 -m lens_agent.live --discovery-seconds 1 \
          > "/capture/$rmw-$scenario.jsonl" || status=$?
        test "$status" -eq 124
        kill -TERM "$speaker"
        wait "$speaker"
        trap - EXIT
      done
    done
  '

for capture in "$output"/rmw_{fastrtps,cyclonedds}_cpp-{healthy,fault}.jsonl; do
  tail -n 1 -- "$capture" > "${capture%.jsonl}.json"
  uv run --locked lens workspace compare fixtures/ws_timer_rate --snapshot "${capture%.jsonl}.json" \
    > "${capture%.jsonl}.comparison.json"
done
