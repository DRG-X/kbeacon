#!/usr/bin/env bash
# Rehearse a locally built or independently authenticated KBeacon Linux archive.
set -euo pipefail
if [[ $# != 2 && $# != 3 ]] || [[ $# == 3 && $3 != --offline-only ]]; then
  echo 'Usage: tools/release/verify-linux-bundle.sh ARCHIVE PYTHON [--offline-only]' >&2
  exit 2
fi
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
archive=$(realpath -- "$1")
python=$(realpath -- "$2")
name=$(basename -- "$archive" .tar.gz)
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
if [[ ! $name =~ ^kbeacon-[0-9]+\.[0-9]+\.[0-9]+-linux-(amd64|arm64)$ ]]; then
  echo 'Expected the original KBeacon Linux archive filename.' >&2
  exit 2
fi

export HOME="$stage/home" ROSLENS_PYTHON="$python"
unset PYTHONPATH ROS_DISTRO
mkdir -- "$HOME"
tar -xzf "$archive" --no-same-owner --no-same-permissions -C "$stage"
cd "$stage"
installer="$stage/$name/install.sh"
installed="$stage/installed"
sh "$installer" "$installed" > install.log 2>&1 || { cat install.log >&2; exit 1; }
tail -n 4 install.log

retry=0
sh "$installer" "$installed" > retry.log 2>&1 || retry=$?
test "$retry" = 2
grep -F 'Existing installations are preserved.' retry.log

healthy="$root/fixtures/snapshots/jazzy-fastrtps-healthy.json"
fault="$root/fixtures/snapshots/jazzy-fastrtps-qos_001.json"
"$installed/bin/roslens" doctor --snapshot "$healthy" --json > healthy.json
fault_status=0
"$installed/bin/lens" doctor --snapshot "$fault" --format sarif > fault.sarif || fault_status=$?
test "$fault_status" = 1
"$installed/bin/python" -I - <<'PY'
import json
from pathlib import Path

healthy = json.loads(Path("healthy.json").read_text())
fault = json.loads(Path("fault.sarif").read_text())
assert healthy["score"] == 100
assert not healthy["findings"]
assert any(
    "QOS-001" in result["ruleId"]
    for run in fault["runs"]
    for result in run["results"]
)
PY
"$installed/bin/roslens" mcp install --client codex > codex.toml
grep -Fx '[mcp_servers.roslens]' codex.toml

if [[ ${3:-} == --offline-only ]]; then
  echo 'Local HTTP demo omitted in offline-only mode.'
else
  setup_status=0
  "$installed/bin/roslens" setup > setup.log || setup_status=$?
  cat setup.log
  # This lane uses a ROS-free environment and expects a missing live observer.
  test "$setup_status" = 1
  grep -F "Dashboard: $installed/" setup.log
  grep -F 'Port 7777: available' setup.log
  PATH="$installed/bin:$PATH" "$installed/bin/python" -I "$root/tools/release/smoke.py" --demo-only
fi

# The product writes user evidence outside of its isolated install directory.
test -s healthy.json && test -s fault.sarif
rm -rf -- "$installed"
test ! -e "$installed/bin/roslens" && test ! -e "$installed/bin/lens"
test -s healthy.json && test -s fault.sarif
printf 'Verified install, recorded diagnostic and uninstall for %s\n' "$name"
