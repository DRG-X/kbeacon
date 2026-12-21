#!/bin/sh
# Download this file, read it, then pass the SHA-256 from a verified release.
set -eu
case "$0" in *install.sh) ;; *) echo "Save and inspect install.sh before running it." >&2; exit 2;; esac
python3 - "$0" "${1:-}" <<'PY'
import hashlib
import pathlib
import sys
if hashlib.sha256(pathlib.Path(sys.argv[1]).read_bytes()).hexdigest() != sys.argv[2]:
    sys.exit("Missing or incorrect SHA-256. Check the signed release manifest.")
PY
if ! command -v pipx >/dev/null 2>&1; then
    python3 -m pip install --user pipx || {
        echo "On Ubuntu run 'sudo apt install pipx' then retry." >&2
        exit 1
    }
    python3 -m pipx ensurepath
    PATH="$(python3 -m site --user-base)/bin:$PATH"
    export PATH
fi
pipx install 'roslens==0.1.0'
echo "Uninstall with: pipx uninstall roslens"
"$(pipx environment --value PIPX_BIN_DIR)/roslens" setup
