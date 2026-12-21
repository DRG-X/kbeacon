#!/usr/bin/env bash
# Stage exactly the candidate wheels, locked dependencies and verified pip bootstrap.
set -euo pipefail
if [[ $# != 2 ]]; then
  echo 'Usage: tools/release/wheelhouse.sh ARTIFACT_DIRECTORY NEW_WHEELHOUSE_DIRECTORY' >&2
  exit 2
fi
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)
python=${ROSLENS_WHEELHOUSE_PYTHON:-"$root/.venv/bin/python"}
if [[ ! -x "$python" ]]; then exit 2; fi
if [[ -z ${ROSLENS_WHEELHOUSE_PYTHON:-} ]] && ! "$python" -c 'import sys; raise SystemExit(sys.version_info[:2] != (3, 12))'; then
  echo 'Prepare the Jazzy wheelhouse with uv sync --locked --no-dev --python 3.12.' >&2
  exit 2
fi
candidate=$(realpath -- "$1")
mkdir -m 0700 -- "$2"
wheelhouse=$(realpath -- "$2")
cp -- "$candidate/wheels/"*.whl "$wheelhouse/"
bootstrap="$wheelhouse/pip-26.2.2-py3-none-any.whl"
curl --proto '=https' --proto-redir '=https' --location --fail --silent --show-error \
  --max-time 60 --output "$bootstrap" \
  https://files.pythonhosted.org/packages/3f/06/3e4420302363fbb71be3c7f35ce042f54bfca330e3e66b3a2e3c4cca579f/pip-26.2.2-py3-none-any.whl
printf '%s  %s\n' fd7f4dfa8190e014013b9f08f3e973f4e4c26ffd179a204895533a7254813a70 "$bootstrap" |
  sha256sum --check
PYTHONPATH="$bootstrap" "$python" -m pip --isolated --no-cache-dir download \
  --require-hashes --only-binary=:all: --requirement "$candidate/runtime.txt" \
  --dest "$wheelhouse"
