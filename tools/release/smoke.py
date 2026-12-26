"""Check both installed entry points with an isolated ROS graph and a bundled demo."""

import json
import os
import signal
import subprocess
import sys
import time
from contextlib import contextmanager
from urllib.request import urlopen


@contextmanager
def run(*args):
    process = subprocess.Popen(args, start_new_session=True)
    try:
        yield process
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()


def check(command, expected, budget):
    started = time.monotonic()
    with run("roslens", *command, "--port", "38189") as server:
        while time.monotonic() - started < budget:
            if server.poll() is not None:
                raise RuntimeError(f"{command[0]} exited {server.returncode}")
            try:
                base = "http://127.0.0.1:38189"
                with urlopen(base + "/api/v1/graph", timeout=1) as stream:
                    names = {node["fqn"] for node in json.load(stream)["nodes"]}
                with urlopen(base, timeout=1) as stream:
                    mounted = b'<div id="root">' in stream.read()
            except OSError:
                pass
            else:
                if expected <= names and mounted:
                    elapsed = time.monotonic() - started
                    if elapsed < budget:
                        print(
                            f"{command[0]} observed {sorted(expected)} in {elapsed:.2f}s"
                        )
                        return
            time.sleep(0.25)
    raise TimeoutError(f"{command[0]} did not observe {expected} within {budget}s")


if __name__ == "__main__":
    check(
        ["demo", "--no-open"],
        {"/fixture_qos_publisher", "/fixture_qos_subscriber"},
        120,
    )
    if sys.argv[1:] == ["--demo-only"]:
        sys.exit(0)
    with (
        run("ros2", "run", "demo_nodes_cpp", "talker"),
        run("ros2", "run", "demo_nodes_cpp", "listener"),
    ):
        check(["up", "--database", "/tmp/live.db"], {"/talker", "/listener"}, 60)
