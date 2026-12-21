#!/usr/bin/env bash
# Use the real rosdep CLI and prepare a deterministic cache from file URLs.
set -euo pipefail

fixture=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
lens=${1:-lens}
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
mkdir "$scratch/sources"
cat >"$scratch/index.yaml" <<'YAML'
type: index
version: 4
distributions: {}
YAML
cat >"$scratch/rules.yaml" <<'YAML'
rclcpp:
  ubuntu:
    noble: [ros-jazzy-rclcpp]
cmake:
  ubuntu:
    noble: [cmake]
ninja-build:
  ubuntu:
    noble: [ninja-build]
roslens_fixture_other_platform:
  debian: [roslens-other-platform]
YAML
printf 'yaml file://%s/rules.yaml\n' "$scratch" >"$scratch/sources/20-fixture.list"
export ROS_HOME="$scratch/ros"
ROSDISTRO_INDEX_URL="file://$scratch/index.yaml" ROSDEP_SOURCE_PATH="$scratch/sources" rosdep update
"$lens" workspace diagnose "$fixture" --rosdep-distro jazzy >"$scratch/report.json"
ROS_HOME="$scratch/empty" "$lens" workspace diagnose "$fixture" --rosdep-distro jazzy >"$scratch/cold.json"
python3 - "$scratch" <<'PY'
import json
import sys
from pathlib import Path

scratch = Path(sys.argv[1])
ready = json.loads((scratch / "report.json").read_text())
cold = json.loads((scratch / "cold.json").read_text())
assert ready["issues"] == [], ready
assert [(item["code"], item["path"], item["line"], item["col"], item["severity"])
        for item in ready["diagnostics"]] == [
    ("DEP-005", "src/rosdep_probe/package.xml", 10, 3, "error"),
    ("DEP-005", "src/rosdep_probe/package.xml", 11, 3, "error"),
], ready
assert "absent from the selected rosdep cache" in ready["diagnostics"][0]["detail"]
assert "no rosdep mapping for the selected Ubuntu release" in ready["diagnostics"][1]["detail"]
assert cold["diagnostics"] == [], cold
assert [issue["code"] for issue in cold["issues"]] == ["rosdep_unavailable"], cold
print("Verified cached key absence, missing Ubuntu mapping and the cold-cache control")
PY
