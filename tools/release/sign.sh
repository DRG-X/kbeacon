#!/usr/bin/env bash
# Run in a network-isolated process. The key is selected by the local operator.
set -euo pipefail
if [[ $# != 3 ]]; then
  echo 'Usage: tools/release/sign.sh ARTIFACT_DIRECTORY COSIGN_PRIVATE_KEY COSIGN_PUBLIC_KEY' >&2
  exit 2
fi
out=$(realpath -- "$1")
private_key=$(realpath -- "$2")
public_key=$(realpath -- "$3")
case "$private_key" in
  "$out"/*) echo 'The signing key must be outside the artifact directory.' >&2; exit 2 ;;
esac
cd "$out"
if [[ -e SHA256SUMS || -e SHA256SUMS.sigstore.json ]]; then
  echo 'Use a fresh artifact directory.' >&2
  exit 2
fi
if [[ -n $(find . -type l -print -quit) ]]; then
  echo 'Candidate artifacts must be regular files and directories.' >&2
  exit 2
fi
find . -type f ! -path './SHA256SUMS' -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS
cosign sign-blob --key "$private_key" --tlog-upload=false --use-signing-config=false \
  --bundle SHA256SUMS.sigstore.json SHA256SUMS
cosign verify-blob --key "$public_key" --insecure-ignore-tlog \
  --bundle SHA256SUMS.sigstore.json SHA256SUMS
sha256sum --check SHA256SUMS
