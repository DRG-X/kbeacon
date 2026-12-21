#!/usr/bin/env bash
# Verify a clean private pipx install and an authenticated disposable SSH PTY.
set -eo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd)
if [[ ${1:-} != --inside ]]; then
  cd "$root"
  stage=$(mktemp -d)
  trap 'rm -rf -- "$stage"' EXIT
  docker build --file docker/m0.Dockerfile --tag roslens-m0-jazzy:test docker
  docker build --file packages/lens-cli/tests/private-install.Dockerfile \
    --tag roslens-private-install:jazzy packages/lens-cli/tests
  npm run build --prefix packages/web
  mkdir "$stage/wheels"
  for package in lens-core lens-server roslens; do
    uv build --package "$package" --wheel --out-dir "$stage/wheels"
  done
  uv export --locked --package roslens --extra tui --no-dev --no-emit-workspace \
    --output-file "$stage/runtime.txt" >/dev/null
  uv run --no-project --python 3.12 --with pip==26.2.2 python -m pip download \
    --require-hashes --only-binary=:all: \
    --requirement "$stage/runtime.txt" --dest "$stage/wheels"
  uv run --no-project --python 3.12 --with pip==26.2.2 python -m pip download \
    --no-deps --only-binary=:all: pip==26.2.2 --dest "$stage/wheels"
  docker run --rm --network none --cpus 2 --memory 2g \
    --mount "type=bind,source=$stage/wheels,target=/wheelhouse,readonly" \
    --mount "type=bind,source=$root/packages/lens-cli/tests/verify-pipx.sh,target=/repo/packages/lens-cli/tests/verify-pipx.sh,readonly" \
    --mount "type=bind,source=$root/fixtures/snapshots/jazzy-fastrtps-qos_001.json,target=/fixture.json,readonly" \
    roslens-private-install:jazzy bash /repo/packages/lens-cli/tests/verify-pipx.sh --inside
  exit
fi

python3 - <<'CHECK'
from socket import if_nameindex

if {name for _, name in if_nameindex()} != {"lo"}:
    raise SystemExit("Run this fixture inside a network-disabled container")
CHECK

source /opt/ros/jazzy/setup.bash
set -u
export ROS_DOMAIN_ID=73 ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
export PIPX_HOME=/tmp/pipx PIPX_BIN_DIR=/tmp/bin PIPX_MAN_DIR=/tmp/man
export PIP_NO_INDEX=1 PIP_FIND_LINKS=/wheelhouse
export PATH="$PIPX_BIN_DIR:$PATH"
pipx install 'roslens[tui]' --python /usr/bin/python3 --pip-args '--no-index --find-links=/wheelhouse'

cat >/tmp/open-browser <<'BROWSER'
#!/bin/sh
printf '%s\n' "$1" > /tmp/browser-url
BROWSER
chmod +x /tmp/open-browser
export BROWSER=/tmp/open-browser
ros2 run demo_nodes_cpp talker >/tmp/talker.log 2>&1 & talker=$!
ros2 run demo_nodes_cpp listener >/tmp/listener.log 2>&1 & listener=$!
capture_start=$(python3 -c 'import time; print(time.monotonic())')
export capture_start
lens up --open --port 38185 --database /tmp/observations.sqlite3 --source pipx-fixture >/tmp/roslens-server.log 2>&1 & server=$!
trap 'kill "$server" "$talker" "$listener" 2>/dev/null || true; wait || true' EXIT
if ! python3 - <<'VERIFY'
import json
import os
import re
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

start = float(os.environ["capture_start"])
url_log = Path("/tmp/browser-url")
while time.monotonic() - start < 60:
    try:
        base = url_log.read_text().strip()
        assert base == "http://127.0.0.1:38185", base
        with urlopen(base + "/api/v1/graph", timeout=1) as response:
            nodes = {node["fqn"] for node in json.load(response)["nodes"]}
        if {"/talker", "/listener"} <= nodes:
            with urlopen(base, timeout=1) as response:
                html = response.read()
            asset = re.search(br'src="(/assets/[^" ]+\.js)"', html)
            assert b'<div id="root">' in html and asset
            with urlopen(base + asset[1].decode(), timeout=1) as response:
                assert response.status == 200 and len(response.read()) > 0
            print(f"pipx and lens up --open supplied the packaged UI with live ROS payload in {time.monotonic() - start:.2f}s")
            try:
                urlopen(Request(base + "/api/v1/health", headers={"Host": "untrusted.invalid"}), timeout=1)
            except HTTPError as response:
                assert response.code == 400, response.code
            else:
                raise AssertionError("The packaged loopback server accepted an untrusted Host")
            print("The packaged loopback server rejected the untrusted Host with HTTP 400.")
            break
    except (OSError, ValueError):
        pass
    time.sleep(.25)
else:
    raise SystemExit("Verified browser dispatch and live packaged graph did not become available")
VERIFY
then
  cat /tmp/roslens-server.log
  exit 1
fi

ssh_stage=$(mktemp -d /run/roslens-ssh.XXXXXX)
mkdir -p /run/sshd
ssh-keygen -q -t ed25519 -N '' -f "$ssh_stage/host"
ssh-keygen -q -t ed25519 -N '' -f "$ssh_stage/client"
printf '[127.0.0.1]:22131 %s\n' "$(cut -d' ' -f1-2 "$ssh_stage/host.pub")" > "$ssh_stage/known_hosts"
cat > "$ssh_stage/sshd.conf" <<EOF
Port 22131
ListenAddress 127.0.0.1
HostKey $ssh_stage/host
PidFile $ssh_stage/sshd.pid
AuthorizedKeysFile $ssh_stage/client.pub
AuthenticationMethods publickey
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin prohibit-password
PermitUserEnvironment no
DisableForwarding yes
UsePAM no
StrictModes yes
EOF
/usr/sbin/sshd -D -e -f "$ssh_stage/sshd.conf" > "$ssh_stage/sshd.log" 2>&1 & sshd=$!
trap 'kill "$sshd" "$server" "$talker" "$listener" 2>/dev/null || true; wait || true' EXIT
export ssh_stage
if ! python3 - <<'VERIFY'
import os
import shlex
import time
from pathlib import Path

import pexpect

root = Path(os.environ["ssh_stage"])
for _ in range(40):
    if "Server listening" in (root / "sshd.log").read_text():
        break
    time.sleep(.1)
else:
    raise RuntimeError("OpenSSH listener timeout")
command = "stty size; exec env NO_COLOR=1 TERM=xterm-256color " + shlex.join([
    "/tmp/bin/lens", "tui", "--snapshot", "/fixture.json"
])
args = ["-F", "/dev/null", "-tt", "-p", "22131", "-o", "BatchMode=yes",
        "-o", "StrictHostKeyChecking=yes", "-o", f"UserKnownHostsFile={root / 'known_hosts'}",
        "-i", str(root / "client"), "root@127.0.0.1", command]
child = pexpect.spawn("/usr/bin/ssh", args, encoding="utf-8", dimensions=(24, 80), timeout=12)
child.expect_exact("24 80")
child.expect_exact("deterministic findings")
child.send("3")
child.expect_exact("/fixture_qos")
child.send("5")
child.expect_exact("QOS-001")
child.send("q")
child.expect(pexpect.EOF)
child.close()
assert child.exitstatus == 0, child.exitstatus
print("Authenticated OpenSSH PTY verified at 80x24 with NO_COLOR and live keyboard navigation of the recorded QOS-001 fixture.")
VERIFY
then
  cat "$ssh_stage/sshd.log"
  exit 1
fi

kill -TERM "$server"
wait "$server" || test "$?" -eq 143
trap 'kill "$sshd" "$talker" "$listener" 2>/dev/null || true; wait || true' EXIT
test -s /tmp/observations.sqlite3
pipx uninstall roslens
test ! -e "$PIPX_BIN_DIR/lens"
test ! -L "$PIPX_BIN_DIR/lens"
python3 - <<'VERIFY'
import sqlite3

with sqlite3.connect("file:/tmp/observations.sqlite3?mode=ro", uri=True) as db:
    assert db.execute("PRAGMA quick_check").fetchone() == ("ok",)
    assert db.execute("SELECT count(*) FROM snapshots").fetchone()[0] > 0
print("Uninstall removed the private CLI and preserved the recorded fixture database.")
VERIFY
