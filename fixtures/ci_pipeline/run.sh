#!/usr/bin/env bash
# Compare a live ROS 2 pipeline report with independent in-process timings.
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
cd "$root"
image=roslens-m0-jazzy:test
docker build --file docker/m0.Dockerfile --tag "$image" docker
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
docker run --rm --pull never --network none --cpus 1 --memory 1g \
  --env ROS_DOMAIN_ID=79 --env ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST \
  --env RMW_IMPLEMENTATION=rmw_cyclonedds_cpp \
  --mount "type=bind,source=$root/fixtures/ci_pipeline/record.py,target=/fixture.py,readonly" \
  "$image" python3 /fixture.py > "$stage/recorded.json"
uv run --locked python - "$stage" <<'PY'
import json
import sys
from pathlib import Path

stage = Path(sys.argv[1])
observations = json.loads((stage / "recorded.json").read_text(encoding="utf-8"))["capture"]
(stage / "capture.json").write_text(json.dumps(observations), encoding="utf-8")
for mode, budget in (("overrun", 0), ("healthy", 10_000)):
    capture = {**observations, "spec": {**observations["spec"], "budget_ms": budget}}
    (stage / f"{mode}.json").write_text(json.dumps(capture), encoding="utf-8")
PY
uv run --locked lens ci pipeline "$stage/capture.json" --output "$stage/report.json"
status=0
uv run --locked lens ci pipeline "$stage/overrun.json" --fail-on-budget \
  --output "$stage/overrun-report.json" || status=$?
test "$status" -eq 1
uv run --locked lens ci pipeline "$stage/healthy.json" --fail-on-budget \
  --output "$stage/healthy-report.json"
uv run --locked python - "$stage" <<'PY'
import json
import sys
from pathlib import Path

stage = Path(sys.argv[1])
report = json.loads((stage / "report.json").read_text(encoding="utf-8"))
expected = json.loads((stage / "recorded.json").read_text(encoding="utf-8"))["ground_truth_ms"]
assert len(report["traces"]) == 40
assert all(trace["end_to_end"] for trace in report["traces"])
measured = {
    f"{stage['from_stage']} → {stage['to_stage']}": stage["timing"]["latency_ms"]
    for stage in report["waterfall"]
}
measured["publish → sink_receive"] = report["end_to_end"]["latency_ms"]
assert measured.keys() == expected.keys()
errors = {
    step: max(abs(measured[step][name] - value) / value for name, value in values.items())
    for step, values in expected.items()
}
print(json.dumps({"traces": len(report["traces"]), "maximum_relative_error_by_step": errors}, indent=2))
assert max(errors.values()) <= 0.10, errors
alert = json.loads((stage / "overrun-report.json").read_text(encoding="utf-8"))["budget_alert"]
assert alert["rule_id"] == "PERF-005" and alert["trace_count"] == 40
assert int(alert["lower_ns"]) > 0
assert json.loads((stage / "healthy-report.json").read_text(encoding="utf-8"))["budget_alert"] is None
print("PERF-005 reported 40 confirmed overruns and the healthy control passed")
PY
