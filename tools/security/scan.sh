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
flags=(--no-verification --no-update --fail --fail-on-scan-errors --concurrency=2)
scan trufflehog git "file://$PWD" "${flags[@]}"
scan trufflehog filesystem . "${flags[@]}"
