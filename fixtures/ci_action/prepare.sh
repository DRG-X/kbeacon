#!/usr/bin/env bash
# Prepare a disposable workspace for the actual private regression Action.
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
mkdir -- "${1:?Select a new fixture staging directory}"
stage=$(cd -- "$1" && pwd)
cd -- "$root"

image=roslens-m0-jazzy:test
docker build --file docker/m0.Dockerfile --tag "$image" docker
case "$(docker info --format '{{.Architecture}}')" in
  x86_64|amd64) arch=x86_64 ;;
  aarch64|arm64) arch=aarch64 ;;
  *) echo 'The ROS fixture needs an x86-64 or ARM64 Docker host' >&2; exit 2 ;;
esac

mkdir -- "$stage/workspace"
uv export --locked --package lens-core --no-dev --no-emit-workspace \
  --output-file "$stage/core.txt" >/dev/null
uv pip install --require-hashes --only-binary :all: --python-version 3.12 \
  --python-platform "$arch-manylinux_2_28" --target "$stage/workspace/python" \
  -r "$stage/core.txt"
cp -r packages/lens-core/src/lens_core packages/lens-agent/lens_agent \
  "$stage/workspace/python/"
cp fixtures/ci_action/driver.py "$stage/workspace/driver.py"

uv run --locked python - "$stage" "$image" <<'PY'
import json
import sys
from pathlib import Path

stage, image = Path(sys.argv[1]), sys.argv[2]
for mode in ("healthy", "fault"):
    scenario = {
        "image": image,
        "workspace": str(stage / "workspace"),
        "expected_nodes": ["/fixture_qos_publisher", "/fixture_qos_subscriber"],
        "readiness_timeout": 30,
        "duration": 6,
        "repetitions": 1,
        "argv": [
            "env",
            "ROS_DOMAIN_ID=79",
            "ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST",
            "RMW_IMPLEMENTATION=rmw_cyclonedds_cpp",
            "PYTHONDONTWRITEBYTECODE=1",
            "bash",
            "-ec",
            'export PYTHONPATH=/workspace/python${PYTHONPATH:+:$PYTHONPATH}; '
            'exec python3 /workspace/driver.py "$1"',
            "roslens-ci-fixture",
            mode,
        ],
    }
    (stage / f"{mode}.json").write_text(json.dumps(scenario, indent=2) + "\n")
PY

uv run --locked lens ci run --scenario "$stage/healthy.json" \
  --output "$stage/healthy-report.json"
uv run --locked lens ci baseline "$stage/healthy-report.json" \
  --output "$stage/baseline.json"
