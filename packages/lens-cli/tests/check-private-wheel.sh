#!/usr/bin/env bash
# Run installed private wheels under the pinned Jazzy ROS interpreter.
set -euo pipefail

packages=$(realpath -e "${1:?Pass the installed Python 3.12 site-packages directory}")
image=${2:-roslens-m0-jazzy:test}
docker run --rm -i --network none --cpus 2 --memory 2g \
  --mount "type=bind,source=$packages,target=/private-wheels,readonly" "$image" bash <<'CONTAINER'
set -eo pipefail
source /opt/ros/jazzy/setup.bash
export PYTHONPATH=/private-wheels${PYTHONPATH:+:$PYTHONPATH}
export ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST ROS_DOMAIN_ID=71 PYTHONDONTWRITEBYTECODE=1
ros2 run demo_nodes_cpp talker >/tmp/talker.log 2>&1 & talker=$!
ros2 run demo_nodes_cpp listener >/tmp/listener.log 2>&1 & listener=$!
/usr/bin/python3 -m lens_cli.main up --port 38185 --database /tmp/observations.sqlite3 --source wheel-smoke >/tmp/server.log 2>&1 & server=$!
trap 'kill "$server" "$talker" "$listener" 2>/dev/null || true; wait || true' EXIT
if ! /usr/bin/python3 - <<'VERIFY'
import json
import re
import time
import urllib.request

base = "http://127.0.0.1:38185"
start = time.monotonic()
while time.monotonic() - start < 30:
    try:
        with urllib.request.urlopen(base + "/api/v1/graph", timeout=1) as response:
            nodes = {item["fqn"] for item in json.load(response)["nodes"]}
        if not {"/talker", "/listener"} <= nodes:
            time.sleep(0.25)
            continue
        with urllib.request.urlopen(base + "/", timeout=1) as response:
            dashboard = response.read()
        assert b'<div id="root">' in dashboard
        script = re.search(br'src="(/assets/[^" ]+\.js)"', dashboard)
        assert script is not None
        with urllib.request.urlopen(base + script.group(1).decode(), timeout=1) as response:
            assert response.status == 200 and len(response.read()) > 0
        print(f"Installed private wheels served a live ROS graph and dashboard in {time.monotonic() - start:.2f}s")
        break
    except (OSError, ValueError):
        time.sleep(0.25)
else:
    raise SystemExit("Packaged dashboard smoke timed out")
VERIFY
then
  cat /tmp/server.log
  exit 1
fi
CONTAINER
