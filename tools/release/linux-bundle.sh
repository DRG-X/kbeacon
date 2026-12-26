#!/usr/bin/env bash
# Stage the Python 3.12 installer from a prebuilt, locked native wheelhouse.
set -euo pipefail
if [[ $# != 3 ]]; then
  echo 'Usage: tools/release/linux-bundle.sh CANDIDATE_DIRECTORY WHEELHOUSE OUTPUT_DIRECTORY' >&2
  exit 2
fi
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
candidate=$(realpath -- "$1")
wheels=$(realpath -- "$2")
out=$(realpath -- "$3")
case $(uname -m) in
  x86_64) arch=amd64 ;;
  aarch64) arch=arm64 ;;
  *) echo 'Unsupported Linux architecture' >&2; exit 2 ;;
esac
[[ $(uname -s) == Linux ]]
shopt -s nullglob
cli=("$wheels"/roslens-*-py3-none-any.whl)
[[ ${#cli[@]} == 1 ]]
version=${cli[0]##*/roslens-}
version=${version%-py3-none-any.whl}
[[ $version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
name="kbeacon-$version-linux-$arch"
[[ ! -e "$out/$name.tar.gz" ]]
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
mkdir -p "$stage/$name/wheelhouse"
for wheel in "$wheels/"*.whl; do
  if [[ ${wheel##*/} != pip-*.whl ]]; then
    cp -- "$wheel" "$stage/$name/wheelhouse/"
  fi
done
cp -- "$root/"{LICENSE,NOTICE} "$stage/$name/"
cp -- "$root/tools/release/install-from-bundle.sh" "$stage/$name/install.sh"
cp -- "$candidate/"{REVISION,RELEASE.md,runtime.txt} "$stage/$name/"
cp -- "$root/docs/THIRD_PARTY.md" "$stage/$name/"
printf '%s\n' "$version" > "$stage/$name/VERSION"
uname -m > "$stage/$name/ARCH"
tar --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner \
  -czf "$stage/$name.tar.gz" -C "$stage" "$name"
mv -- "$stage/$name.tar.gz" "$out/"
