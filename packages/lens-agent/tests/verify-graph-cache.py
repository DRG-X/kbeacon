"""Check current graph evidence and independent QoS models in an isolated ROS domain."""

from __future__ import annotations

import time
from contextlib import ExitStack

import rclpy
from example_interfaces.action import Fibonacci
from lens_agent.observer import ObserverNode
from lens_agent.snapshot import _qos_profile, capture_graph
from lens_core.models import Endpoint
from rclpy.action import ActionClient, ActionServer, graph
from rclpy.context import Context
from rclpy.duration import Duration
from rclpy.node import Node, NodeNameNonExistentError, TopicEndpointInfo
from rclpy.qos import (
    DurabilityPolicy,
    LivelinessPolicy,
    QoSProfile,
    ReliabilityPolicy,
    qos_profile_sensor_data,
)
from std_msgs.msg import String

_TOPIC = "/cache_probe"
_INFINITE = (1 << 63) - 1


def verify_policy_values() -> None:
    input_policy = QoSProfile(
        depth=7,
        reliability=ReliabilityPolicy.RELIABLE,
        durability=DurabilityPolicy.TRANSIENT_LOCAL,
        liveliness=LivelinessPolicy.MANUAL_BY_TOPIC,
        deadline=Duration(nanoseconds=_INFINITE),
        lifespan=Duration(nanoseconds=2_000_000),
        liveliness_lease_duration=Duration(nanoseconds=3_000_000),
    )
    info = TopicEndpointInfo(qos_profile=input_policy)
    first = _qos_profile(info)
    assert first.model_dump() == {
        "reliability": "reliable",
        "durability": "transient_local",
        "history": "keep_last",
        "depth": 7,
        "deadline_ms": None,
        "deadline_infinite": True,
        "lifespan_ms": 2,
        "liveliness": "manual_by_topic",
        "liveliness_lease_ms": 3,
        "liveliness_lease_infinite": False,
    }
    first.depth = 100
    assert _qos_profile(info).depth == 7

    input_policy.deadline = Duration(nanoseconds=4_000_000)
    input_policy.lifespan = Duration(nanoseconds=5_000_000)
    input_policy.liveliness_lease_duration = Duration(nanoseconds=_INFINITE)
    changed = _qos_profile(info)
    assert changed.deadline_ms == 4 and not changed.deadline_infinite
    assert changed.lifespan_ms == 5
    assert changed.liveliness_lease_infinite and changed.liveliness_lease_ms is None


def wait_for_publisher(observer: ObserverNode, reliability: str) -> Endpoint:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        graph = capture_graph(observer, "graph-cache-fixture")
        assert "/_lens_agent" not in {node.fqn for node in graph.nodes}
        endpoints = [
            endpoint
            for node in graph.nodes
            for endpoint in node.endpoints
            if endpoint.topic == _TOPIC and endpoint.kind == "pub"
        ]
        if [endpoint.qos.reliability for endpoint in endpoints] == [reliability]:
            return endpoints[0]
        time.sleep(0.025)
    raise AssertionError(f"Current {reliability} publisher was not discovered")


def verify_endpoint_equivalence(observer: ObserverNode) -> None:
    own_fqn = observer.get_fully_qualified_name()
    expected = set()
    for kind, method in (
        ("pub", observer.get_publishers_info_by_topic),
        ("sub", observer.get_subscriptions_info_by_topic),
    ):
        for info in method(_TOPIC):
            name = f"{info.node_namespace.rstrip('/')}/{info.node_name}"
            if name != own_fqn:
                expected.add(
                    (
                        kind,
                        name,
                        info.topic_type,
                        bytes(info.endpoint_gid).hex(),
                        _qos_profile(info).model_dump_json(),
                    )
                )
    assert {item[0] for item in expected} == {"pub", "sub"}
    graph = capture_graph(observer, "graph-cache-fixture")
    assert expected == {
        (
            endpoint.kind,
            node.fqn,
            endpoint.type,
            endpoint.gid,
            endpoint.qos.model_dump_json(),
        )
        for node in graph.nodes
        for endpoint in node.endpoints
        if endpoint.topic == _TOPIC
    }


def verify_graph() -> None:
    context = Context()
    rclpy.init(args=[], context=context)
    with ExitStack() as stack:
        stack.callback(context.try_shutdown)
        observer = ObserverNode(context)
        stack.callback(observer.destroy_node)
        source = Node(
            "cache_probe",
            context=context,
            use_global_arguments=False,
            enable_rosout=False,
            start_parameter_services=False,
        )
        stack.callback(source.destroy_node)
        observer.create_subscription(
            String, _TOPIC, lambda _message: None, qos_profile_sensor_data
        )
        source.create_subscription(
            String, _TOPIC, lambda _message: None, qos_profile_sensor_data
        )
        publisher = source.create_publisher(
            String,
            _TOPIC,
            QoSProfile(depth=5, reliability=ReliabilityPolicy.RELIABLE),
        )
        first = wait_for_publisher(observer, "reliable")
        verify_endpoint_equivalence(observer)
        first.qos.reliability = "unknown"
        same = wait_for_publisher(observer, "reliable")
        assert first.gid == same.gid

        assert source.destroy_publisher(publisher)
        source.create_publisher(
            String,
            _TOPIC,
            QoSProfile(depth=5, reliability=ReliabilityPolicy.BEST_EFFORT),
        )
        replacement = wait_for_publisher(observer, "best_effort")
        verify_endpoint_equivalence(observer)
        assert replacement.gid != same.gid


def verify_action_queries() -> None:
    context = Context()
    rclpy.init(args=[], context=context)
    with ExitStack() as stack:
        stack.callback(context.try_shutdown)
        observer = ObserverNode(context)
        stack.callback(observer.destroy_node)
        server = Node("action_server", context=context)
        stack.callback(server.destroy_node)
        client = Node("action_client", context=context)
        stack.callback(client.destroy_node)

        def verify(expected) -> None:
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                try:
                    servers = graph.get_action_server_names_and_types_by_node(
                        observer, "action_server", "/"
                    )
                    clients = graph.get_action_client_names_and_types_by_node(
                        observer, "action_client", "/"
                    )
                except NodeNameNonExistentError:
                    time.sleep(0.025)
                    continue
                captured = capture_graph(observer, "action-cache-fixture")
                nodes = {node.fqn: node for node in captured.nodes}
                observed_server = nodes.get("/action_server")
                observed_client = nodes.get("/action_client")
                if (
                    servers == clients == expected
                    and observed_server is not None
                    and observed_client is not None
                    and [
                        (entry.name, entry.types)
                        for entry in observed_server.action_servers
                    ]
                    == expected
                    and [
                        (entry.name, entry.types)
                        for entry in observed_client.action_clients
                    ]
                    == expected
                ):
                    assert not observed_server.action_clients
                    assert not observed_client.action_servers
                    return
                time.sleep(0.025)
            raise AssertionError(f"Fixture action graph did not match {expected}")

        verify([])
        for name in ("/action_cache_probe", "/action_cache_replacement"):
            with ExitStack() as entities:
                server_action = ActionServer(
                    server, Fibonacci, name, lambda _: Fibonacci.Result()
                )
                entities.callback(server_action.destroy)
                client_action = ActionClient(client, Fibonacci, name)
                entities.callback(client_action.destroy)
                verify([(name, ["example_interfaces/action/Fibonacci"])])
            verify([])


if __name__ == "__main__":
    verify_policy_values()
    verify_graph()
    print("Current endpoint QoS, replacement and snapshot isolation passed")
    verify_action_queries()
    print("Current action graph matches the installed ROS action queries")
