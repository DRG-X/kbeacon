#!/usr/bin/env bash
# Linux x86-64. Release digests from the upstream GitHub release metadata.
set -euo pipefail
dest=${1:?supply an empty directory for scanners}
mkdir -p "$dest"
fetch() {
  local exe=$1 url=$2 digest=$3
  curl --proto '=https' --proto-redir '=https' --retry 2 -fsSL "$url" -o "$dest/$exe.tar.gz"
  echo "$digest  $dest/$exe.tar.gz" | sha256sum --check
  tar -C "$dest" -xzf "$dest/$exe.tar.gz" -- "$exe"
}
fetch gitleaks https://github.com/gitleaks/gitleaks/releases/download/v8.30.1/gitleaks_8.30.1_linux_x64.tar.gz \
  551f6fc83ea457d62a0d98237cbad105af8d557003051f41f3e7ca7b3f2470eb
fetch trufflehog https://github.com/trufflesecurity/trufflehog/releases/download/v3.100.2/trufflehog_3.100.2_linux_amd64.tar.gz \
  95768c11ecada399e88df145e9ea00fee3a83f473a63498892b492b168b06ee6
