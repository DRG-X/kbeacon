"""Record a one-shot ROS 2 graph snapshot using the shared v1 contract."""

from __future__ import annotations

import argparse
import math
import os
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING, Literal

import rclpy
from lens_core.models import (
    CLOCK_MESSAGE_TYPE,
    DIAGNOSTIC_MESSAGE_TYPE,
    DIAGNOSTIC_TOPICS,
    Action,
    ClockState,
    Endpoint,
    Node,
    QoS,
    Service,
    Snapshot,
    TfFrame,
    TfSnapshot,
    Topic,
)
from rclpy.action import graph as action_graph
from rclpy.context import Context
from rclpy.executors import SingleThreadedExecutor
from rclpy.impl.implementation_singleton import rclpy_implementation
from rclpy.node import NodeNameNonExistentError
from rclpy.qos import (
    DurabilityPolicy,
    HistoryPolicy,
    LivelinessPolicy,
    ReliabilityPolicy,
    qos_profile_sensor_data,
)
from rclpy.utilities import get_rmw_implementation_identifier
from tf2_msgs.msg import TFMessage

from lens_agent.diagnostics import DiagnosticsCollector
from lens_agent.host import HostReader
from lens_agent.observer import ObserverNode
from lens_agent.sampling import TopicSampler

if TYPE_CHECKING:
    from rclpy.node import TopicEndpointInfo

_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_DISCOVERY_ENV = ("ROS_LOCALHOST_ONLY", "ROS_AUTOMATIC_DISCOVERY_RANGE")
_INFINITE_DURATION = (1 << 63) - 1


def _fully_qualified(name: str, namespace: str) -> str:
    return f"{namespace.rstrip('/')}/{name}"


def _milliseconds(nanoseconds: int) -> float | None:
    # RMW commonly reports either zero (default) or its infinite duration sentinel.
    return nanoseconds / 1e6 if 0 < nanoseconds < _INFINITE_DURATION else None


@lru_cache(maxsize=128)
def _qos_template(
    reliability: int,
    durability: int,
    history: int,
    depth: int,
    deadline_ns: int,
    lifespan_ns: int,
    liveliness: int,
    liveliness_lease_ns: int,
) -> QoS:
    return QoS.model_validate(
        {
            "reliability": ReliabilityPolicy(reliability).name.lower(),
            "durability": DurabilityPolicy(durability).name.lower(),
            "history": HistoryPolicy(history).name.lower(),
            "depth": depth,
            "deadline_ms": _milliseconds(deadline_ns),
            "deadline_infinite": deadline_ns == _INFINITE_DURATION,
            "lifespan_ms": _milliseconds(lifespan_ns),
            "liveliness": LivelinessPolicy(liveliness).name.lower(),
            "liveliness_lease_infinite": liveliness_lease_ns == _INFINITE_DURATION,
            "liveliness_lease_ms": _milliseconds(liveliness_lease_ns),
        }
    )


def _qos_profile(info: TopicEndpointInfo) -> QoS:
    qos = info.qos_profile
    # Only cache the normalization of the current policy values. The input is
    # queried on every poll and snapshots each own their mutable QoS models.
    return _qos_template(
        qos.reliability,
        qos.durability,
        qos.history,
        qos.depth,
        qos.deadline.nanoseconds,
        qos.lifespan.nanoseconds,
        qos.liveliness,
        qos.liveliness_lease_duration.nanoseconds,
    ).model_copy()


def _endpoint(
    info: TopicEndpointInfo,
    node_fqn: str,
    topic: str,
    kind: Literal["pub", "sub"],
) -> Endpoint:
    return Endpoint(
        node_fqn=node_fqn,
        topic=topic,
        type=info.topic_type,
        kind=kind,
        gid=bytes(info.endpoint_gid).hex(),
        qos=_qos_profile(info),
    )


def _collect_endpoints(
    observer: ObserverNode, own_fqn: str
) -> dict[str, list[Endpoint]]:
    endpoints: dict[str, list[Endpoint]] = defaultdict(list)
    readers = (
        (
            "pub",
            observer.get_publishers_info_by_topic,
            getattr(rclpy_implementation, "rclpy_get_publishers_info_by_topic", None),
        ),
        (
            "sub",
            observer.get_subscriptions_info_by_topic,
            getattr(
                rclpy_implementation, "rclpy_get_subscriptions_info_by_topic", None
            ),
        ),
    )
    with observer.handle:
        for topic, _types in sorted(observer.get_topic_names_and_types()):
            for kind, public_read, native_read in readers:
                if native_read is None:
                    for info in public_read(topic):
                        fqn = _fully_qualified(info.node_name, info.node_namespace)
                        if fqn != own_fqn:
                            endpoints[fqn].append(_endpoint(info, fqn, topic, kind))
                    continue
                # Discovery already returns fully qualified ROS names. ObserverNode
                # takes no remaps, so the public wrapper's expansion is redundant.
                for info in native_read(observer.handle, topic, False):
                    fqn = _fully_qualified(info["node_name"], info["node_namespace"])
                    if fqn == own_fqn:
                        continue
                    qos = info["qos_profile"]
                    endpoints[fqn].append(
                        Endpoint(
                            node_fqn=fqn,
                            topic=topic,
                            type=info["topic_type"],
                            kind=kind,
                            gid=bytes(info["endpoint_gid"]).hex(),
                            qos=_qos_template(
                                qos["reliability"],
                                qos["durability"],
                                qos["history"],
                                qos["depth"],
                                qos["deadline"].nanoseconds,
                                qos["lifespan"].nanoseconds,
                                qos["liveliness"],
                                qos["liveliness_lease_duration"].nanoseconds,
                            ).model_copy(),
                        )
                    )
    for node_endpoints in endpoints.values():
        node_endpoints.sort(
            key=lambda endpoint: (endpoint.topic, endpoint.kind, endpoint.gid)
        )
    return endpoints


@dataclass
class _FrameReading:
    first_arrival: float
    last_arrival: float
    count: int = 0
    parent: str = ""
    stamp: datetime | None = None
    parents: set[str] = field(default_factory=set)

    def as_model(self, name: str, now: datetime) -> TfFrame:
        interval = self.last_arrival - self.first_arrival
        return TfFrame(
            id=name,
            parent=self.parent or None,
            is_static=False,
            rate_hz=(self.count - 1) / interval if interval > 0 else None,
            last_stamp=self.stamp,
            age_ms=(now - self.stamp).total_seconds() * 1000 if self.stamp else None,
            conflicts=sorted(self.parents - {self.parent}),
        )


class _TransformSample:
    def __init__(self) -> None:
        self.frames: dict[str, _FrameReading] = {}

    def receive(self, message: TFMessage) -> None:
        arrival = time.monotonic()
        for transform in message.transforms:
            child = transform.child_frame_id
            if not child:
                continue
            reading = self.frames.setdefault(child, _FrameReading(arrival, arrival))
            if reading.last_arrival != arrival or reading.count == 0:
                reading.count += 1
            reading.last_arrival = arrival
            reading.parent = transform.header.frame_id
            reading.parents.add(reading.parent)
            stamp = transform.header.stamp
            reading.stamp = _EPOCH + timedelta(
                seconds=stamp.sec, microseconds=stamp.nanosec // 1000
            )


def _collect_nodes(
    observer: ObserverNode, own_fqn: str, endpoints: dict[str, list[Endpoint]]
) -> list[Node]:
    nodes = []
    for name, namespace in sorted(observer.get_node_names_and_namespaces()):
        fqn = _fully_qualified(name, namespace)
        if fqn == own_fqn:
            continue
        node_endpoints = endpoints.get(fqn, [])
        # rcl_action discovers servers and clients from feedback publishers
        # and subscriptions respectively.
        action_directions = {
            endpoint.kind
            for endpoint in node_endpoints
            if endpoint.topic.endswith("/_action/feedback")
        }
        try:
            services = observer.get_service_names_and_types_by_node(name, namespace)
            clients = observer.get_client_names_and_types_by_node(name, namespace)
            action_servers = (
                action_graph.get_action_server_names_and_types_by_node(
                    observer, name, namespace
                )
                if "pub" in action_directions
                else []
            )
            action_clients = (
                action_graph.get_action_client_names_and_types_by_node(
                    observer, name, namespace
                )
                if "sub" in action_directions
                else []
            )
        except NodeNameNonExistentError:
            # Discovery can change between visits to the node and its interfaces.
            continue
        nodes.append(
            Node(
                fqn=fqn,
                name=name,
                namespace=namespace,
                endpoints=node_endpoints,
                services=[
                    Service(name=n, types=sorted(t)) for n, t in sorted(services)
                ],
                clients=[Service(name=n, types=sorted(t)) for n, t in sorted(clients)],
                action_servers=[
                    Action(name=n, types=sorted(t)) for n, t in sorted(action_servers)
                ],
                action_clients=[
                    Action(name=n, types=sorted(t)) for n, t in sorted(action_clients)
                ],
            )
        )
    return nodes


def capture_graph(observer: ObserverNode, source_id: str) -> Snapshot:
    own_fqn = observer.get_fully_qualified_name()
    nodes = _collect_nodes(observer, own_fqn, _collect_endpoints(observer, own_fqn))
    topic_types: dict[str, set[str]] = defaultdict(set)
    service_types: dict[str, set[str]] = defaultdict(set)
    action_types: dict[str, set[str]] = defaultdict(set)
    clock_publishers = set()
    for node in nodes:
        for endpoint in node.endpoints:
            topic_types[endpoint.topic].add(endpoint.type)
            if (
                endpoint.kind == "pub"
                and endpoint.topic == "/clock"
                and endpoint.type == CLOCK_MESSAGE_TYPE
            ):
                clock_publishers.add(node.fqn)
        for service in node.services + node.clients:
            service_types[service.name].update(service.types)
        for action in node.action_servers + node.action_clients:
            action_types[action.name].update(action.types)
    now = datetime.now(timezone.utc)
    return Snapshot(
        source_id=source_id,
        ts=now,
        ros_distro=os.environ.get("ROS_DISTRO", "unknown"),
        rmw=get_rmw_implementation_identifier(),
        domain_id=observer.context.get_domain_id(),
        env={key: os.environ[key] for key in _DISCOVERY_ENV if key in os.environ},
        nodes=nodes,
        topics=[Topic(name=n, types=sorted(t)) for n, t in sorted(topic_types.items())],
        services=[
            Service(name=n, types=sorted(t)) for n, t in sorted(service_types.items())
        ],
        actions=[
            Action(name=n, types=sorted(t)) for n, t in sorted(action_types.items())
        ],
        clock=ClockState(
            clock_publisher=next(iter(clock_publishers))
            if len(clock_publishers) == 1
            else None
        ),
    )


def record_snapshot(*, source_id: str, discovery_seconds: float = 3.0) -> Snapshot:
    """Capture discovered interfaces, a bounded TF sample and recent diagnostics."""

    if not math.isfinite(discovery_seconds) or discovery_seconds < 0:
        raise ValueError("discovery_seconds must be finite and nonnegative")
    context = Context()
    rclpy.init(args=[], context=context)
    try:
        observer = ObserverNode(context)
        try:
            executor = SingleThreadedExecutor(context=context)
            try:
                executor.add_node(observer)
                transforms = _TransformSample()
                observer.create_subscription(
                    TFMessage, "/tf", transforms.receive, qos_profile_sensor_data
                )
                diagnostics = DiagnosticsCollector()
                diagnostic_topics = TopicSampler(
                    observer, diagnostics.listeners(), lambda _topic: None
                )
                host = HostReader()
                host.read()
                deadline = time.monotonic() + discovery_seconds
                poll = 0.0
                while (now := time.monotonic()) < deadline:
                    if now >= poll:
                        diagnostic_topics.reconcile(
                            (
                                _endpoint(
                                    info,
                                    _fully_qualified(
                                        info.node_name, info.node_namespace
                                    ),
                                    topic,
                                    "pub",
                                )
                                for topic in DIAGNOSTIC_TOPICS
                                for info in observer.get_publishers_info_by_topic(topic)
                                if info.topic_type == DIAGNOSTIC_MESSAGE_TYPE
                            ),
                            now,
                        )
                        poll = now + 0.2
                    executor.spin_once(
                        timeout_sec=max(0, min(poll, deadline) - time.monotonic())
                    )
                snapshot = capture_graph(observer, source_id)
                snapshot.host = host.read()
                snapshot.diagnostics = diagnostics.snapshot(time.monotonic())
                snapshot.tf = TfSnapshot(
                    frames=[
                        frame.as_model(name, snapshot.ts)
                        for name, frame in sorted(transforms.frames.items())
                    ]
                )
                return snapshot
            finally:
                executor.shutdown()
        finally:
            observer.destroy_node()
    finally:
        context.try_shutdown()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-id", default="local")
    parser.add_argument("--discovery-seconds", type=float, default=3.0)
    parser.add_argument(
        "--output", default="-", help="Snapshot JSON path, or - for stdout"
    )
    args = parser.parse_args()
    if not args.source_id:
        parser.error("--source-id must not be empty")
    if not math.isfinite(args.discovery_seconds) or args.discovery_seconds < 0:
        parser.error("--discovery-seconds must be finite and nonnegative")
    snapshot = record_snapshot(
        source_id=args.source_id, discovery_seconds=args.discovery_seconds
    )
    output = snapshot.model_dump_json(indent=2)
    if args.output == "-":
        print(output)
    else:
        Path(args.output).write_text(output + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
