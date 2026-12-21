#!/usr/bin/env bash
# Build local artifacts for review from the selected tracked revision.
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
cd "$root"
if [[ $# != 1 ]]; then
  echo 'Usage: tools/release/prepare.sh NEW_OUTPUT_DIRECTORY' >&2
  exit 2
fi
if [[ -n $(git status --porcelain --untracked-files=no) ]]; then
  echo 'Commit tracked changes before assembling a release candidate.' >&2
  exit 2
fi
umask 077
mkdir -- "$1"
out=$(realpath -- "$1")
revision=$(git rev-parse HEAD)
sources=(
  lens-core
  lens-server
  lens-bags
  lens-workspace
  lens-ci
  lens-migrate
  roslens
)
mkdir -- "$out/wheels"
npm run build --prefix packages/web
for package in "${sources[@]}"; do
  uv build --package "$package" --wheel --out-dir "$out/wheels"
done
if [[ -f "$out/wheels/.gitignore" ]]; then
  unlink -- "$out/wheels/.gitignore"
fi
uv export --locked --no-dev --all-extras --no-emit-workspace \
  --output-file "$out/runtime.txt" >/dev/null
git archive --format=tar --prefix=lens_agent/ "$revision:packages/lens-agent" |
  gzip -n > "$out/lens_agent.tar.gz"
git archive --format=zip --prefix=roslens-action/ "$revision:packages/lens-ci" \
  action.yml README.md LICENSE NOTICE > "$out/roslens-action.zip"
python3 tools/release/check_package_licenses.py "$out" "${sources[@]}"
npm sbom --prefix packages/web --omit=dev --sbom-format=cyclonedx > "$out/dashboard.cdx.json"
printf '%s\n' "$revision" > "$out/REVISION"
python3 tools/release/notes.py "$out"
