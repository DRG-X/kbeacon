#!/usr/bin/env bash
# Download and authenticate the public Linux release before site promotion.
set -euo pipefail
if [[ $# != 3 ]]; then
  echo 'Usage: tools/release/verify-public-release.sh OWNER/REPO VERSION_TAG NEW_OUTPUT_DIRECTORY' >&2
  exit 2
fi
repository=$1
tag=$2
output=$3
if [[ ! $repository =~ ^[A-Za-z0-9][A-Za-z0-9-]*/[A-Za-z0-9][A-Za-z0-9_.-]*$ ||
      ! $tag =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  echo 'Expected the approved GitHub owner/repo and a vMAJOR.MINOR.PATCH tag.' >&2
  exit 2
fi
command -v cosign >/dev/null || { echo 'Install Cosign before verifying the release.' >&2; exit 2; }

mkdir -- "$output"
output=$(realpath -- "$output")
trap 'if [[ -n "$output" ]]; then rm -rf -- "$output"; fi' EXIT
trap 'exit 1' HUP INT TERM
pushd "$output" >/dev/null
base="https://github.com/$repository/releases/download/$tag"
identity="https://github.com/$repository/.github/workflows/release-candidate.yml@refs/tags/$tag"
issuer=https://token.actions.githubusercontent.com

download() {
  curl --proto '=https' --proto-redir '=https' --fail --silent --show-error \
    --location --retry 2 --max-time 300 --output "$1" "$base/$1"
}

verify() {
  cosign verify-blob --bundle "$1.sigstore.json" \
    --certificate-identity "$identity" --certificate-oidc-issuer "$issuer" "$1"
}

download SHA256SUMS
download SHA256SUMS.sigstore.json
verify SHA256SUMS
for arch in amd64 arm64; do
  archive="kbeacon-${tag#v}-linux-$arch.tar.gz"
  for asset in "$archive" "$archive.sigstore.json" "image-notices-linux-$arch.zip" \
    {dashboard,python,ubuntu}-linux-"$arch".cdx.json; do
    # Authenticate just the files downloaded by this preflight.
    entry=$(awk -v path="./$asset" '$2 == path { print }' SHA256SUMS)
    if [[ ! $entry =~ ^[0-9a-f]{64}[[:blank:]]{2}\./[^[:space:]]+$ ]]; then
      echo "Missing or ambiguous manifest entry for $asset." >&2
      exit 1
    fi
    download "$asset"
    printf '%s\n' "$entry" | sha256sum --strict --check
  done
  verify "$archive"
done
popd >/dev/null
printf 'Verified the release manifest, Linux archives, notices and inventories in %s\n' "$output"
output=
