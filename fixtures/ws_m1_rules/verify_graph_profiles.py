"""Verify the live action-server and mixed publisher-profile findings."""

import subprocess
import sys
from contextlib import ExitStack

import rclpy
from lens_core.models import Snapshot
from lens_core.rules import evaluate_snapshot
from lens_server.store import SnapshotStore
from live_rules import require_isolation
from rclpy.action import ActionClient, ActionServer
from rclpy.node import Node
from rclpy.qos import QoSProfile, ReliabilityPolicy
from std_msgs.msg import String
from tf2_msgs.action import LookupTransform
from verify import stop
from verify_node_exit import wait_for

SOURCE = "graph-profiles"
ACTION = "/fixture_lookup"
TOPIC = "/fixture_mixed_profiles"
SERVER = "/fixture_graph_server"
CLIENT = "/fixture_graph_client"
RULES = {"GRAPH-009", "QOS-008"}


def discovered(
    snapshot: Snapshot, *, server_present: bool, reliabilities: list[str]
) -> bool:
    nodes = {node.fqn: node for node in snapshot.nodes}
    if not nodes.keys() >= {SERVER, CLIENT}:
        return False
    client = next(
        (action for action in nodes[CLIENT].action_clients if action.name == ACTION),
        None,
    )
    server = next(
        (action for action in nodes[SERVER].action_servers if action.name == ACTION),
        None,
    )
    action_type = ["tf2_msgs/action/LookupTransform"]
    publishers = [
        endpoint
        for name in (SERVER, CLIENT)
        for endpoint in nodes[name].endpoints
        if endpoint.kind == "pub" and endpoint.topic == TOPIC
    ]
    return (
        client is not None
        and client.types == action_type
        and (server is not None) == server_present
        and (server is None or server.types == action_type)
        and {endpoint.node_fqn for endpoint in publishers} == {SERVER, CLIENT}
        and sorted(endpoint.qos.reliability for endpoint in publishers) == reliabilities
    )


def main() -> None:
    require_isolation()
    rclpy.init(args=[])
    with ExitStack() as resources:
        resources.callback(rclpy.try_shutdown)
        server = Node(SERVER[1:])
        resources.callback(server.destroy_node)
        client = Node(CLIENT[1:])
        resources.callback(client.destroy_node)
        action = ActionClient(client, LookupTransform, ACTION)
        resources.callback(action.destroy)
        server.create_publisher(String, TOPIC, 10)
        best_effort = client.create_publisher(
            String,
            TOPIC,
            QoSProfile(depth=10, reliability=ReliabilityPolicy.BEST_EFFORT),
        )
        store = SnapshotStore()
        resources.callback(store.close)
        observer = resources.enter_context(
            subprocess.Popen(
                [sys.executable, "-m", "lens_agent.live", "--source-id", SOURCE],
                stdout=subprocess.PIPE,
                bufsize=0,
            )
        )
        resources.callback(stop, observer)
        fault = wait_for(
            observer,
            store,
            lambda snapshot: discovered(
                snapshot,
                server_present=False,
                reliabilities=["best_effort", "reliable"],
            ),
        )
        findings = {
            finding.rule_id: finding
            for finding in evaluate_snapshot(fault)
            if finding.rule_id in RULES
        }
        assert findings.keys() == RULES
        assert findings["GRAPH-009"].entities == [ACTION, CLIENT]
        assert findings["GRAPH-009"].evidence[0].payload == {
            "action": ACTION,
            "client_nodes": [CLIENT],
            "observed_server_types": [],
        }
        assert findings["QOS-008"].entities == [TOPIC, CLIENT, SERVER]
        assert findings["QOS-008"].evidence[0].payload == {
            "topic": TOPIC,
            "type": "std_msgs/msg/String",
            "differing_policies": {"reliability": ["best_effort", "reliable"]},
        }

        action_server = ActionServer(
            server, LookupTransform, ACTION, lambda _: LookupTransform.Result()
        )
        resources.callback(action_server.destroy)
        assert client.destroy_publisher(best_effort)
        client.create_publisher(String, TOPIC, 10)
        healthy = wait_for(
            observer,
            store,
            lambda snapshot: (
                discovered(
                    snapshot,
                    server_present=True,
                    reliabilities=["reliable", "reliable"],
                )
                and action.server_is_ready()
            ),
        )
        assert not {finding.rule_id for finding in evaluate_snapshot(healthy)} & RULES
        print(
            f"{healthy.ros_distro} {healthy.rmw}: GRAPH-009 and QOS-008 opened with "
            "live evidence and cleared after their matching controls",
        )


if __name__ == "__main__":
    main()
