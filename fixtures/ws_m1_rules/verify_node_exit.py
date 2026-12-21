"""Verify node disappearance evidence over a real, private ROS graph."""

import selectors
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import datetime

import rclpy
from lens_core.models import Snapshot
from lens_server.store import SnapshotStore
from rclpy.node import Node

WORKER = "/observed_worker"
PEER = "/stable_peer"
MESSAGE = "Intentional fixture error before node shutdown"


def wait_for(
    observer: subprocess.Popen[bytes],
    store: SnapshotStore,
    predicate: Callable[[Snapshot], bool],
) -> Snapshot:
    assert observer.stdout is not None
    until = time.monotonic() + 15
    with selectors.DefaultSelector() as selector:
        selector.register(observer.stdout, selectors.EVENT_READ)
        while (remaining := until - time.monotonic()) > 0:
            if not selector.select(remaining):
                break
            line = observer.stdout.readline()
            if not line:
                raise RuntimeError("The observer exited before the next sample")
            snapshot = Snapshot.model_validate_json(line)
            store.record(snapshot)
            if predicate(snapshot):
                return snapshot
    raise RuntimeError("Timed out waiting for node discovery or rule evidence")


def main() -> None:
    rclpy.init()
    nodes = [Node(PEER.strip("/")), Node(WORKER.strip("/"))]
    store = SnapshotStore()
    with subprocess.Popen(
        [sys.executable, "-m", "lens_agent.live", "--source-id", "node-exit"],
        stdout=subprocess.PIPE,
        bufsize=0,
    ) as observer:
        try:
            wait_for(
                observer,
                store,
                lambda snap: {PEER, WORKER} <= {item.fqn for item in snap.nodes},
            )
            nodes[-1].get_logger().error(MESSAGE)
            wait_for(
                observer,
                store,
                lambda snap: any(
                    log.node == WORKER and log.message == MESSAGE for log in snap.logs
                ),
            )
            assert not any(
                item.rule_id == "LOG-003" for item in store.findings("node-exit")
            )
            nodes.pop().destroy_node()
            wait_for(
                observer,
                store,
                lambda _: any(
                    item.rule_id == "LOG-003" for item in store.findings("node-exit")
                ),
            )
            [finding] = [
                item
                for item in store.findings("node-exit")
                if item.rule_id == "LOG-003"
            ]
            assert finding.entities == [WORKER]
            payload = finding.evidence[0].payload
            assert isinstance(payload, dict) and payload["message"] == MESSAGE
            missing, logged = payload["disappeared_at"], payload["log_at"]
            assert isinstance(missing, str) and isinstance(logged, str)
            lag = (
                datetime.fromisoformat(missing) - datetime.fromisoformat(logged)
            ).total_seconds()
            assert 0 <= lag <= 5

            nodes.append(Node(WORKER.strip("/")))
            returned = wait_for(
                observer,
                store,
                lambda snap: WORKER in {item.fqn for item in snap.nodes},
            )
            assert returned.observations.disappeared_since == {}
            wait_for(
                observer,
                store,
                lambda _: (
                    not any(
                        item.rule_id == "LOG-003"
                        for item in store.findings("node-exit")
                    )
                ),
            )
            print(
                f"{returned.rmw}: LOG-003 opened, then resolved; log led graph loss by {lag:.3f} s."
            )
        finally:
            observer.terminate()
            try:
                observer.wait(timeout=5)
            except subprocess.TimeoutExpired:
                observer.kill()
            store.close()
            for node in nodes:
                node.destroy_node()
            rclpy.shutdown()


if __name__ == "__main__":
    main()
