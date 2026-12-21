"""Verify both cross-language service pairs in the isolated ROS graph."""

import sys
import time
from pathlib import Path

import rclpy
from lens_agent.observer import ObserverNode
from lens_agent.snapshot import capture_graph
from rclpy.context import Context
from rclpy.executors import SingleThreadedExecutor
from std_srvs.srv import Trigger

PAIRS = (
    ("/one/ready", "/one/ready_server_py", "/one/ready_client_cpp"),
    ("/two/ready", "/two/ready_server_cpp", "/two/ready_client_py"),
)


def logged_replies(client: str) -> int:
    path = Path(client.rsplit("/", 1)[1] + ".log")
    return path.read_text(encoding="utf-8").count("Ready service confirmed")


def main(output: Path) -> None:
    context = Context()
    rclpy.init(args=[], context=context)
    node = ObserverNode(context)
    executor = SingleThreadedExecutor(context=context)
    executor.add_node(node)
    try:
        for service, _, _ in PAIRS:
            client = node.create_client(Trigger, service)
            if not client.wait_for_service(timeout_sec=12):
                raise RuntimeError(f"Unavailable readiness service {service}")
            future = client.call_async(Trigger.Request())
            executor.spin_until_future_complete(future, timeout_sec=3)
            if not future.done() or not future.result().success:
                raise RuntimeError(f"No successful Trigger reply from {service}")
            if future.result().message != "ready":
                raise RuntimeError(f"Unexpected reply message from {service}")
            node.destroy_client(client)
        before = {client: logged_replies(client) for _, _, client in PAIRS}
        deadline = time.monotonic() + 10
        while (remaining := deadline - time.monotonic()) > 0:
            executor.spin_once(timeout_sec=min(remaining, 0.2))
        confirmed = {
            client: logged_replies(client) - before[client] for _, _, client in PAIRS
        }
        if any(count < 2 for count in confirmed.values()):
            raise RuntimeError(f"Missing async request/reply traffic: {confirmed}")
        snapshot = capture_graph(node, "scaffold-services")
        if not {name for _, *names in PAIRS for name in names}.issubset(
            item.fqn for item in snapshot.nodes
        ):
            raise RuntimeError("A generated node did not remain in the live graph")
        output.write_text(snapshot.model_dump_json(), encoding="utf-8")
        print(f"Confirmed async service replies in 10 s: {confirmed}", file=sys.stderr)
    finally:
        executor.shutdown()
        node.destroy_node()
        context.try_shutdown()


if __name__ == "__main__":
    main(Path(sys.argv[1]))
