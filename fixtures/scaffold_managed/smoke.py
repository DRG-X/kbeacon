"""Verify lifecycle-controlled heartbeats and loading a registered C++ component."""

import sys
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path

import rclpy
from lens_agent.observer import ObserverNode
from lens_agent.snapshot import capture_graph
from lifecycle_msgs.msg import State, Transition
from lifecycle_msgs.srv import ChangeState, GetState
from rclpy.context import Context
from rclpy.executors import SingleThreadedExecutor
from std_msgs.msg import String

LIFECYCLE_NODES = ("/fixture/managed_py", "/fixture/managed_cpp")
COMPONENT = "/fixture/composed_cpp"
NODES = (*LIFECYCLE_NODES, COMPONENT)


def main(output: Path) -> None:
    context = Context()
    rclpy.init(args=[], context=context)
    node = ObserverNode(context)
    executor = SingleThreadedExecutor(context=context)
    executor.add_node(node)
    counts: Counter[str] = Counter()

    def receiver(name: str) -> Callable[[String], None]:
        def receive(message: String) -> None:
            if message.data == "ready":
                counts[name] += 1

        return receive

    def spin_for(seconds: float) -> None:
        deadline = time.monotonic() + seconds
        while (remaining := deadline - time.monotonic()) > 0:
            executor.spin_once(timeout_sec=min(remaining, 0.1))

    def call(client, request):
        if not client.wait_for_service(timeout_sec=5):
            raise RuntimeError(f"Lifecycle service unavailable: {client.srv_name}")
        future = client.call_async(request)
        executor.spin_until_future_complete(future, timeout_sec=3)
        if not future.done() or (reply := future.result()) is None:
            raise RuntimeError(f"Lifecycle service did not reply: {client.srv_name}")
        return reply

    try:
        for name in NODES:
            node.create_subscription(String, f"{name}/status", receiver(name), 10)
        changes = {
            name: node.create_client(ChangeState, f"{name}/change_state")
            for name in LIFECYCLE_NODES
        }
        states = {
            name: node.create_client(GetState, f"{name}/get_state")
            for name in LIFECYCLE_NODES
        }
        for state in states.values():
            actual = call(state, GetState.Request()).current_state.id
            if actual != State.PRIMARY_STATE_UNCONFIGURED:
                raise RuntimeError(
                    f"Expected an unconfigured lifecycle node, got {actual}"
                )
        deadline = time.monotonic() + 15
        while counts[COMPONENT] < 2 and time.monotonic() < deadline:
            executor.spin_once(timeout_sec=0.1)
        if counts[COMPONENT] < 2 or any(counts[name] for name in LIFECYCLE_NODES):
            raise RuntimeError(f"Invalid heartbeats before activation: {dict(counts)}")

        def transition(value: int, expected: int) -> None:
            for name, client in changes.items():
                request = ChangeState.Request(transition=Transition(id=value))
                if not call(client, request).success:
                    raise RuntimeError(f"Transition {value} failed on {name}")
                actual = call(states[name], GetState.Request()).current_state.id
                if actual != expected:
                    raise RuntimeError(
                        f"Expected state {expected} on {name}, got {actual}"
                    )

        transition(Transition.TRANSITION_CONFIGURE, State.PRIMARY_STATE_INACTIVE)
        spin_for(0.5)
        if any(counts[name] for name in LIFECYCLE_NODES):
            raise RuntimeError("A lifecycle scaffold published before activation")
        transition(Transition.TRANSITION_ACTIVATE, State.PRIMARY_STATE_ACTIVE)
        before = counts.copy()
        spin_for(10)
        received = {name: counts[name] - before[name] for name in NODES}
        if any(count < 2 for count in received.values()):
            raise RuntimeError(f"Missing recurring heartbeat in 10 seconds: {received}")
        snapshot = capture_graph(node, "scaffold-managed")
        if not set(NODES).issubset(item.fqn for item in snapshot.nodes):
            raise RuntimeError("A generated scaffold did not remain on the ROS graph")
        transition(Transition.TRANSITION_DEACTIVATE, State.PRIMARY_STATE_INACTIVE)
        spin_for(0.3)
        before = counts.copy()
        spin_for(0.5)
        if any(counts[name] != before[name] for name in LIFECYCLE_NODES):
            raise RuntimeError(
                "A lifecycle scaffold kept publishing after deactivation"
            )
        output.write_text(snapshot.model_dump_json(), encoding="utf-8")
        print(
            f"Lifecycle transitions passed; 10 s heartbeats: {received}",
            file=sys.stderr,
        )
    finally:
        executor.shutdown()
        node.destroy_node()
        context.try_shutdown()


if __name__ == "__main__":
    main(Path(sys.argv[1]))
