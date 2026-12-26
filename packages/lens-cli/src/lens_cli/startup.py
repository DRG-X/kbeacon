"""Local startup checks and explicitly requested PyPI metadata lookup."""

import json
import os
import platform
import re
import socket
import subprocess
import sys
from datetime import timedelta
from importlib.metadata import version
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

from lens_server.store import SnapshotStore

from lens_cli.connection import load_snapshot


def seed_demo(store: SnapshotStore) -> None:
    here = Path(__file__).resolve().parent
    fixtures = here / "fixtures"
    if not fixtures.is_dir():
        fixtures = here.parents[3] / "fixtures" / "snapshots"
    for name in ("healthy", "qos_001"):
        capture = load_snapshot(fixtures / f"jazzy-fastrtps-{name}.json")
        # Replay the recorded graph over three ticks for the live debounce gate.
        for offset in (-2, -1, 0):
            store.record(
                capture.model_copy(
                    update={"ts": capture.ts + timedelta(milliseconds=offset)}
                )
            )


def interpreters() -> list[str]:
    choices = [sys.executable]
    if sys.platform.startswith("linux") and Path("/usr/bin/python3").exists():
        choices.append("/usr/bin/python3")
    return list(dict.fromkeys(choices))


def imports(cmd: list[str], code: str) -> bool:
    try:
        return (
            subprocess.run(
                [*cmd, "-c", code],
                timeout=8,
                cwd=Path(__file__).resolve().parent,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            ).returncode
            == 0
        )
    except (OSError, subprocess.TimeoutExpired):
        return False


def observer() -> list[str] | None:
    # Probe the whole observer, since a discoverable rclpy can still have
    # a different CPython ABI or lack its ROS-generated dependencies.
    for executable in interpreters():
        # The source checkout keeps the ROS-only package outside the uv workspace.
        paths = []
        here = Path(__file__).resolve().parent
        if here.parent.name == "src" and here.parents[1].name == "lens-cli":
            paths.append(str(here.parents[2] / "lens-agent"))
        if sys.platform.startswith("linux"):
            paths.append("/usr/lib/python3/dist-packages")
        bootstrap = f"import sys; sys.path.extend({paths!r}); "
        if imports([executable], bootstrap + "import lens_agent.live"):
            return [
                executable,
                "-c",
                bootstrap
                + "import runpy; runpy.run_module('lens_agent.live',run_name='__main__')",
            ]
    return None


def available(port: int) -> bool:
    try:
        with socket.socket() as sock:
            if os.name == "posix":
                # Use the same TCP bind behavior as asyncio's Unix HTTP server.
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("127.0.0.1", port))
            return True
    except OSError:
        return False


def setup(port: int, directory: Path | None) -> int:
    print("OS:", platform.system(), platform.release())
    distro = os.environ.get("ROS_DISTRO", "")
    distro = distro if re.fullmatch("[a-z][a-z0-9_]*", distro) else ""
    paths = sorted(Path("/opt/ros").glob("*/setup.bash"))
    source = next(
        (
            f"source {p}"
            for p in paths
            if re.fullmatch("[a-z][a-z0-9_]*", p.parent.name)
        ),
        "roslens demo",
    )
    print("ROS_DISTRO:", distro or f"missing. Try {source}")
    current = imports([sys.executable], "import rclpy")
    print("rclpy:", "available" if current else "unavailable in " + sys.executable)
    cmd = observer() if distro else None
    if cmd:
        print("Observer Python:", cmd[0], "Run roslens up")
    else:
        print(
            "Live setup: source ROS and run pipx reinstall --python /usr/bin/python3 roslens on Ubuntu, or run roslens demo"
        )
    free = available(port)
    print(
        f"Port {port}:",
        "available"
        if free
        else f"busy. Try roslens demo --port {7778 if port != 7778 else 7779}",
    )
    print(
        "Dashboard:",
        directory
        or "missing. Run npm run build --prefix packages/web in the checkout or pipx reinstall roslens",
    )
    return 0 if current and cmd and free and directory else 1


def check_update() -> int:
    print("Installed:", version("roslens"))
    try:
        with urlopen("https://pypi.org/pypi/roslens/json", timeout=5) as response:
            latest = json.loads(response.read(4_000_000))["info"]["version"]
    except HTTPError as exc:
        if exc.code == 404:
            print("No PyPI listing found for roslens.")
            return 1
        raise
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError("Unexpected PyPI response") from exc
    if not isinstance(latest, str) or not re.fullmatch(
        r"[a-zA-Z0-9.+!-]{1,100}", latest
    ):
        raise ValueError("Unexpected PyPI version")
    print("PyPI:", latest)
    return 0
