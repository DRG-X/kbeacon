#!/bin/sh
# Verify the signed archive before extracting it and running this installer.
set -eu
if [ "$#" -gt 1 ]; then
    echo "Usage: sh install.sh [new-venv-directory]" >&2
    exit 2
fi
bundle=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
if [ ! -r "$bundle/VERSION" ] || [ ! -r "$bundle/ARCH" ] || [ ! -d "$bundle/wheelhouse" ]; then
    echo "Run the installer from the extracted, verified KBeacon archive." >&2
    exit 2
fi
version=$(cat "$bundle/VERSION")
architecture=$(cat "$bundle/ARCH")
python=${ROSLENS_PYTHON:-python3.12}

if [ "$(uname -s)" != Linux ] || [ "$(uname -m)" != "$architecture" ]; then
    echo "This KBeacon archive requires Linux $architecture." >&2
    exit 2
fi
if ! "$python" -c 'import sys, venv; raise SystemExit(sys.version_info[:2] != (3, 12))'; then
    echo "Install Python 3.12 with venv support or set ROSLENS_PYTHON to its executable." >&2
    exit 2
fi

wheelhouse=$bundle/wheelhouse
set -- "${1:-$HOME/.local/share/kbeacon/venv-$version}"
target=$1
parent=$(dirname -- "$target")
mkdir -p -- "$parent"
if ! mkdir -- "$target"; then
    echo "Choose a new environment directory. Existing installations are preserved." >&2
    exit 2
fi
trap 'if [ -n "$target" ]; then rm -rf -- "$target"; fi' EXIT
trap 'exit 1' HUP INT TERM
"$python" -I -m venv "$target"
PIP_CONFIG_FILE=/dev/null "$target/bin/python" -I -m pip --isolated --disable-pip-version-check install \
    --no-index --only-binary=:all: --find-links "$wheelhouse" \
    "roslens[bag,workspace,ci,migrate,tui]==$version"
"$target/bin/python" -I -m pip --isolated check
printf '\nRun "%s/bin/roslens" setup and "%s/bin/roslens" demo.\n' "$target" "$target"
target=
