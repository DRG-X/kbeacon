#!/usr/bin/env bash
# Confirm that the production regression runner detects an injected flaky ROS node.
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
cd "$root"
image=roslens-m0-jazzy:test
docker build --file docker/m0.Dockerfile --tag "$image" docker
case "$(docker info --format '{{.Architecture}}')" in
  x86_64|amd64) arch=x86_64 ;;
  aarch64|arm64) arch=aarch64 ;;
  *) echo 'The ROS fixture needs an x86-64 or ARM64 Docker host' >&2; exit 2 ;;
esac
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
uv export --locked --package lens-core --no-dev --no-emit-workspace \
  --output-file "$stage/core.txt" >/dev/null
uv pip install --require-hashes --only-binary :all: --python-version 3.12 \
  --python-platform "$arch-manylinux_2_28" --target "$stage/python" -r "$stage/core.txt"
cp -r packages/lens-core/src/lens_core "$stage/python/"
cp -r packages/lens-agent/lens_agent "$stage/python/"
cp fixtures/ci_flaky/driver.py "$stage/driver.py"
uv run --locked lens ci run --image "$image" --workspace "$stage" \
  --expected-node /scenario_anchor --duration 6 \
  --repetitions 3 --output "$stage/report.json" -- \
  bash -ec 'export ROS_DOMAIN_ID=78 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST RMW_IMPLEMENTATION=rmw_cyclonedds_cpp; export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/workspace/python${PYTHONPATH:+:$PYTHONPATH}; exec python3 /workspace/driver.py'
uv run --locked lens ci compare "$stage/report.json" "$stage/report.json" --json > "$stage/comparison.json"
uv run --locked python - "$stage/comparison.json" <<'PY'
import json
import sys
from pathlib import Path

comparison = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
flaky = {item["node"]: item for item in comparison["flaky_nodes"]}
detected = flaky["/injected_flaky"]
assert detected["present_runs"] == ["run-1", "run-3"], detected
assert detected["missing_runs"] == ["run-2"], detected
assert not flaky.get("/scenario_anchor", {}).get("missing_runs"), flaky
print("Jazzy Cyclone DDS observed /injected_flaky in runs 1 and 3 and correctly flagged its absence in run 2.")
PY
