"""Check real heartbeat delivery from installed scaffold packages and fragments."""

import sys
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import rclpy
from lens_agent.observer import ObserverNode
from lens_agent.snapshot import capture_graph
from rclpy.context import Context
from rclpy.executors import SingleThreadedExecutor
from std_msgs.msg import String

HEARTBEATS = (
    "/scaffold/scaffold_py/status",
    "/scaffold/scaffold_cpp/status",
    "/launch_fragment/scaffold_py/status",
    "/params_fragment/scaffold_cpp/status",
)


def main(output: Path) -> None:
    counts: Counter[str] = Counter()
    context = Context()
    rclpy.init(args=[], context=context)
    node = ObserverNode(context)
    executor = SingleThreadedExecutor(context=context)
    executor.add_node(node)

    def receiver(topic: str) -> Callable[[String], None]:
        def receive(message: String) -> None:
            if message.data == "ready":
                counts[topic] += 1

        return receive

    try:
        for topic in HEARTBEATS:
            node.create_subscription(String, topic, receiver(topic), 10)
        discovery_deadline = time.monotonic() + 20
        while len(counts) < len(HEARTBEATS) and time.monotonic() < discovery_deadline:
            executor.spin_once(timeout_sec=0.2)
        if len(counts) != len(HEARTBEATS):
            raise SystemExit(
                f"No heartbeat reached the probe for {sorted(set(HEARTBEATS) - counts.keys())}"
            )
        before = counts.copy()
        smoke_deadline = time.monotonic() + 10
        while time.monotonic() < smoke_deadline:
            executor.spin_once(timeout_sec=0.2)
        counts.subtract(before)
        if any(counts[topic] < 2 for topic in HEARTBEATS):
            raise SystemExit(
                f"Each launched scaffold must send recurring heartbeats: {dict(counts)}"
            )
        snapshot = capture_graph(node, "scaffold-smoke")
        expected = {topic.removesuffix("/status") for topic in HEARTBEATS}
        if not expected.issubset(item.fqn for item in snapshot.nodes):
            raise SystemExit("A fixture node left the ROS graph during the smoke check")
        output.write_text(snapshot.model_dump_json(), encoding="utf-8")
        print(
            f"10 s live heartbeat counts: {dict(sorted(counts.items()))}",
            file=sys.stderr,
        )
    finally:
        executor.shutdown()
        node.destroy_node()
        context.try_shutdown()


if __name__ == "__main__":
    main(Path(sys.argv[1]))
