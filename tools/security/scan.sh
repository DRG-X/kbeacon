#!/usr/bin/env bash
# Run at the root of a clean full clone. Do not print discovered credentials in CI.
set -euo pipefail
test "$(git rev-parse --is-shallow-repository)" = false
test -z "$(git status --porcelain)"
umask 077
logs=$(mktemp -d)
trap 'rm -f "$logs/results" && rmdir "$logs"' EXIT
scan() {
  echo "Checking $1 $2"
  if ! "$@" >"$logs/results" 2>&1; then
    echo "Scan failed. Inspect findings locally without sharing raw output." >&2
    exit 1
  fi
}
scan gitleaks git --redact --log-opts=--all .
scan gitleaks dir --redact .
# The only reviewed matches are captured DDS GIDs and two invalid userinfo tests.
for source in git filesystem; do
  target=.
  if [[ $source == git ]]; then target="file://$PWD"; fi
  echo "Checking trufflehog $source"
  trufflehog "$source" "$target" --no-verification --no-update --fail-on-scan-errors \
    --concurrency=2 --json | python3 tools/security/review.py
done
