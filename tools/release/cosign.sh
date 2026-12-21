#!/usr/bin/env bash
set -euo pipefail
case $(uname -m) in
 x86_64) arch=amd64; digest=318a99ade4156a0c4113aa983b46c0a0830fa7896a096c63121ee47b610a94c6 ;;
 aarch64) arch=arm64; digest=bbb2ebc765f483cf9fac42da8763dddc2b55b350ee12ea0c44a520a6d6d52334 ;;
 *) exit 2 ;;
esac
curl --proto '=https' --proto-redir '=https' --fail --silent --show-error \
  --location --max-time 150 --output "$RUNNER_TEMP/cosign" \
  "https://github.com/sigstore/cosign/releases/download/v3.1.6/cosign-linux-$arch"
printf '%s  %s\n' "$digest" "$RUNNER_TEMP/cosign" | sha256sum --check
sudo install -m 0755 "$RUNNER_TEMP/cosign" /usr/local/bin/cosign
