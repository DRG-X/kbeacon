"""Exercise generated action endpoints inside a network-disabled container."""

import sys
import time
from pathlib import Path

import rclpy
from action_msgs.msg import GoalStatus
from example_interfaces.action import Fibonacci
from lens_agent.observer import ObserverNode
from lens_agent.snapshot import capture_graph
from rclpy.action import ActionClient
from rclpy.context import Context
from rclpy.executors import SingleThreadedExecutor
from rclpy.node import Node

PAIRS = (
    ("/one/fibonacci", "/one/fib_server_py", "/one/fib_client_cpp"),
    ("/two/fibonacci", "/two/fib_server_cpp", "/two/fib_client_py"),
)
TYPE = "example_interfaces/action/Fibonacci"
EXPECTED_LOG = "Fibonacci result: 0,1,1,2,3,5,8,13,21"


def confirmations(client: str) -> int:
    path = Path(client.rsplit("/", 1)[1] + ".log")
    return path.read_text(encoding="utf-8").count(EXPECTED_LOG)


def main(output: Path) -> None:
    context = Context()
    rclpy.init(args=[], context=context)
    observer = ObserverNode(context)
    probe = Node(
        "fixture_action_probe",
        context=context,
        enable_rosout=False,
        start_parameter_services=False,
    )
    executor = SingleThreadedExecutor(context=context)
    executor.add_node(probe)

    def await_result(future):
        executor.spin_until_future_complete(future, timeout_sec=4)
        if not future.done() or (result := future.result()) is None:
            raise RuntimeError("Timed out waiting for the action reply")
        return result

    try:
        for action, _, _ in PAIRS:
            client = ActionClient(probe, Fibonacci, action)
            try:
                if not client.wait_for_server(timeout_sec=12):
                    raise RuntimeError(f"Action server unavailable on {action}")
                rejected = await_result(
                    client.send_goal_async(Fibonacci.Goal(order=21))
                )
                if rejected.accepted:
                    raise RuntimeError(f"Accepted a goal outside the bound on {action}")
                goal = await_result(client.send_goal_async(Fibonacci.Goal(order=0)))
                if not goal.accepted:
                    raise RuntimeError(f"Rejected a valid zero-order goal on {action}")
                reply = await_result(goal.get_result_async())
                if reply.status != GoalStatus.STATUS_SUCCEEDED or list(
                    reply.result.sequence
                ) != [0]:
                    raise RuntimeError(f"Incorrect zero-order result on {action}")
            finally:
                client.destroy()

        deadline = time.monotonic() + 10
        while (remaining := deadline - time.monotonic()) > 0:
            time.sleep(min(0.2, remaining))
        confirmed = {client: confirmations(client) for _, _, client in PAIRS}
        if any(count != 1 for count in confirmed.values()):
            raise RuntimeError(
                f"Expected exactly one async result per client: {confirmed}"
            )

        snapshot = capture_graph(observer, "scaffold-actions")
        nodes = {node.fqn: node for node in snapshot.nodes}
        for action, server, client in PAIRS:
            for fqn, kind in ((server, "action_servers"), (client, "action_clients")):
                observations = getattr(nodes[fqn], kind)
                if not any(
                    item.name == action and TYPE in item.types for item in observations
                ):
                    raise RuntimeError(f"Missing action endpoint {fqn} {action}")
        output.write_text(snapshot.model_dump_json(), encoding="utf-8")
        print(
            f"Verified async action results in both directions: {confirmed}",
            file=sys.stderr,
        )
    finally:
        executor.shutdown()
        probe.destroy_node()
        observer.destroy_node()
        context.try_shutdown()


if __name__ == "__main__":
    main(Path(sys.argv[1]))
