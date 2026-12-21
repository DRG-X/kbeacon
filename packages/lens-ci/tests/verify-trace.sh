#!/usr/bin/env bash
# Record and verify a read-only ROS 2 userspace trace in a disposable container.
set -eo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd)
if [[ ${1:-} != --inside ]]; then
  cd "$root"
  image=roslens-deep-trace:test
  docker build -f packages/lens-ci/tests/trace.Dockerfile -t "$image" packages/lens-ci/tests
  case "$(docker info --format '{{.Architecture}}')" in
    x86_64|amd64) arch=x86_64 ;;
    aarch64|arm64) arch=aarch64 ;;
    *) echo 'Trace verification needs an x86-64 or ARM64 Docker host' >&2; exit 2 ;;
  esac
  stage=$(mktemp -d)
  trap 'rm -rf -- "$stage"' EXIT
  uv export --locked --package lens-ci --no-dev --no-emit-workspace \
    --output-file "$stage/runtime.txt" >/dev/null
  uv pip install --require-hashes --only-binary :all: --python-version 3.12 \
    --python-platform "$arch-manylinux_2_28" --target "$stage/python" -r "$stage/runtime.txt"
  docker run --rm --network none --cpus 1 --memory 1g --shm-size=256m \
    --mount "type=bind,source=$root,target=/repo,readonly" \
    --mount "type=bind,source=$stage/python,target=/python,readonly" "$image" \
    bash /repo/packages/lens-ci/tests/verify-trace.sh --inside
  exit
fi

source /opt/ros/jazzy/setup.bash
export PYTHONPATH="/python:/repo/packages/lens-core/src:/repo/packages/lens-ci/src${PYTHONPATH:+:$PYTHONPATH}"
export ROS_DOMAIN_ID=59 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST PYTHONDONTWRITEBYTECODE=1
stage=$(mktemp -d)
children=()
cleanup() {
  if ((${#children[@]})); then
    kill "${children[@]}" 2>/dev/null || true
    wait "${children[@]}" 2>/dev/null || true
  fi
  lttng destroy roslens-fixture >/dev/null 2>&1 || true
  rm -rf -- "$stage"
}
trap cleanup EXIT
lttng create roslens-fixture --output="$stage/ctf"
lttng enable-channel --userspace --subbuf-size=64K --num-subbuf=2 roslens
lttng enable-event --userspace --channel=roslens 'ros2:*'
lttng add-context --userspace --channel=roslens --type=vpid --type=vtid
lttng start
/opt/ros/jazzy/lib/demo_nodes_cpp/listener >"$stage/listener.log" 2>&1 & children+=("$!")
/opt/ros/jazzy/lib/demo_nodes_cpp/talker >"$stage/talker.log" 2>&1 & children+=("$!")
for ((attempt = 0; attempt < 60; attempt++)); do
  if [[ $(grep -c 'I heard:' "$stage/listener.log") -ge 3 ]]; then break; fi
  sleep 0.25
done
if [[ $(grep -c 'I heard:' "$stage/listener.log") -lt 3 ]]; then
  cat "$stage/listener.log" "$stage/talker.log" >&2
  echo 'The trace fixture did not receive three messages' >&2
  exit 1
fi
lttng stop
lttng destroy roslens-fixture
python3 -m lens_ci trace "$stage/ctf" --output "$stage/timeline.json"
python3 - "$stage/timeline.json" <<'PY'
import json
import sys
from pathlib import Path

import bt2

payload = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
timelines = payload["timelines"]
assert len(timelines) == 1
timeline = timelines[0]
assert timeline["event_count"] > 0
assert all(span["duration_ns"] > 0 for span in timeline["callback_spans"])
assert len({span["pid"] for span in timeline["callback_spans"]}) == 2
assert {event["kind"] for event in timeline["executor_events"]} == {"ready", "wait", "execute"}
assert {event["kind"] for event in timeline["message_observations"] if event["topic"] == "/chatter"} == {"publish", "take"}
assert timeline["discard_notifications"] == 0
print(json.dumps({
    "babeltrace_version": bt2.__version__,
    "recognized_events": timeline["event_count"],
    "callback_spans": len(timeline["callback_spans"]),
    "unpaired_callback_events": timeline["unpaired_callback_events"],
    "executor_events": len(timeline["executor_events"]),
    "message_observations": len(timeline["message_observations"]),
    "message_flows": len(timeline["message_flows"]),
    "unlinked_takes": timeline["unlinked_takes"],
    "discard_notifications": timeline["discard_notifications"],
}, indent=2))
PY
