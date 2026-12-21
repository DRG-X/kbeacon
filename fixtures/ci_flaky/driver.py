"""Observe a benign simulated ROS talker absent from the second scenario run."""

import os
import signal
import socket
import subprocess
import sys
from pathlib import Path

from lens_agent.live import LiveObserver

TALKER = Path("/opt/ros/jazzy/lib/demo_nodes_cpp/talker")


def main() -> None:
    if {name for _, name in socket.if_nameindex()} != {"lo"}:
        raise SystemExit("Run this fixture in a network-disabled container")
    run_id = os.environ["ROSLENS_CI_RUN_ID"]
    processes = []
    try:
        nodes = ["scenario_anchor"]
        if run_id != "run-2":
            nodes.append("injected_flaky")
        for node in nodes:
            processes.append(
                subprocess.Popen(
                    [
                        str(TALKER),
                        "--ros-args",
                        "-r",
                        f"__node:={node}",
                        "-r",
                        f"chatter:={node}_chatter",
                    ],
                    stdout=sys.stderr,
                    stderr=sys.stderr,
                )
            )
        with LiveObserver(source_id=run_id, discovery_seconds=4) as observer:
            for snapshot in observer.snapshots():
                if any(process.poll() is not None for process in processes):
                    raise RuntimeError("A fixture talker exited unexpectedly")
                print(snapshot.model_dump_json(), flush=True)
    finally:
        for process in processes:
            process.send_signal(signal.SIGTERM)
        for process in processes:
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)


if __name__ == "__main__":
    main()
