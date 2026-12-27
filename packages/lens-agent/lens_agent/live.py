"""Run a passive ROS 2 observer and emit one v1 Snapshot JSON object per line."""

from __future__ import annotations

import argparse
import json
import math
import os
import queue
import re
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import ExitStack
from datetime import timedelta
from pathlib import Path
from typing import cast

import rclpy
from lens_core.models import (
    GraphObservations,
    MonitoringState,
    MonitorMode,
    ObserverBudget,
    Snapshot,
)
from rclpy.context import Context
from rclpy.executors import ExternalShutdownException

from lens_agent.diagnostics import DiagnosticsCollector
from lens_agent.host import HostReader
from lens_agent.observer import ObserverNode
from lens_agent.observer_executor import ObserverExecutor
from lens_agent.processes import ProcessReader
from lens_agent.readers import ClockReader, NodeReader, RosoutReader
from lens_agent.sampling import TopicSampler, TopicSelection, validate_fields
from lens_agent.snapshot import capture_graph
from lens_agent.transforms import TransformReader

_MODES = {"rate_only", "field_sample", "header_latency", "off", "on_demand"}
_ROS_NAME = re.compile(r"(?:/[a-zA-Z_][a-zA-Z_0-9]*)+")
_MAX_COMMAND_CHARS = 4096
_PUMP_DRAIN_INTERVAL = 0.1
_OBSERVATIONS: tuple[str, ...] = (
    "unpublished_since",
    "unsubscribed_since",
    "unserved_since",
)


def _ros_name(name: str) -> None:
    if len(name) > 256 or not _ROS_NAME.fullmatch(name):
        raise ValueError("expected a fully qualified ROS name")


def _conditions(
    snapshot: Snapshot, previous: GraphObservations, previous_nodes: set[str]
) -> GraphObservations:
    publishers = set()
    subscribers = set()
    services = set()
    clients = set()
    for node in snapshot.nodes:
        for endpoint in node.endpoints:
            (publishers if endpoint.kind == "pub" else subscribers).add(endpoint.topic)
        services.update(service.name for service in node.services)
        clients.update(client.name for client in node.clients)
    expected = (subscribers - publishers, publishers - subscribers, clients - services)
    visible = {node.fqn for node in snapshot.nodes}
    # Keep disappearance evidence only while at least one known peer stays visible.
    disappeared = {
        name: stamp
        for name, stamp in previous.disappeared_since.items()
        if name not in visible and snapshot.ts - stamp <= timedelta(seconds=10)
    }
    if visible & previous_nodes:
        disappeared.update(
            (name, snapshot.ts) for name in sorted(previous_nodes - visible)
        )
    else:
        disappeared.clear()
    return GraphObservations(
        disappeared_since=disappeared,
        **{
            name: {
                key: getattr(previous, name).get(key, snapshot.ts)
                for key in sorted(keys)
            }
            for name, keys in zip(_OBSERVATIONS, expected)
        },
    )


class LiveObserver:
    """Own the ROS context in the calling thread and accept queued control updates."""

    def __init__(
        self, *, source_id: str, interval: float = 1, discovery_seconds: float = 3
    ):
        if not source_id or not math.isfinite(interval) or interval < 1:
            raise ValueError(
                "source_id is required and interval must be at least one second"
            )
        if not math.isfinite(discovery_seconds) or discovery_seconds < 0:
            raise ValueError("discovery_seconds must be finite and nonnegative")
        self.source_id = source_id
        self.interval = interval
        self.discovery_seconds = discovery_seconds
        self._budget = ObserverBudget()
        self._stack: ExitStack | None = None
        self._commands: queue.Queue[tuple[str, TopicSelection | None]] = queue.Queue(
            maxsize=128
        )

    def __enter__(self) -> LiveObserver:
        if self._stack is not None:
            raise RuntimeError("observer is already open")
        with ExitStack() as setup:
            context = Context()
            rclpy.init(args=[], context=context)
            setup.callback(context.try_shutdown)
            self._node = ObserverNode(context)
            setup.callback(self._node.destroy_node)
            self._executor = ObserverExecutor(self._node)
            setup.callback(self._executor.shutdown)
            self._reader = NodeReader(self._node)
            setup.callback(self._reader.close)
            self._clock = ClockReader()
            self._tf = TransformReader()
            self._logs = RosoutReader()
            self._diagnostics = DiagnosticsCollector()
            self._processes = ProcessReader()
            self._host = HostReader()
            self._topics = TopicSampler(
                self._node,
                {
                    "/clock": self._clock.receive,
                    "/parameter_events": self._reader.receive,
                    "/rosout": self._logs.receive,
                    "/tf": lambda message, now: self._tf.receive("/tf", message, now),
                    "/tf_static": lambda message, now: self._tf.receive(
                        "/tf_static", message, now
                    ),
                    **self._diagnostics.listeners(),
                },
                self._clock.now_ns,
                clock_reader=self._clock.receive_serialized,
            )
            setup.callback(self._topics.close)
            self._stack = setup.pop_all()
        return self

    def __exit__(self, *exc: object) -> None:
        if self._stack is not None:
            self._stack.close()
            self._stack = None

    def set_monitor_mode(
        self, topic: str, mode: MonitorMode, fields: tuple[str, ...] = ()
    ) -> None:
        _ros_name(topic)
        if mode not in _MODES:
            raise ValueError("unknown monitor mode")
        validate_fields(fields)
        self._commands.put_nowait((topic, TopicSelection(mode, fields)))

    def fetch_params(self, node: str) -> None:
        _ros_name(node)
        self._commands.put_nowait((node, None))

    def _apply_commands(self, current: Snapshot) -> None:
        topics = {topic.name for topic in current.topics}
        while not self._commands.empty():
            target, selection = self._commands.get_nowait()
            if selection is None:
                self._reader.refresh(target)
            elif target in topics:
                self._topics.set_mode(target, selection)

    def snapshots(self, *, stop: threading.Event | None = None) -> Iterator[Snapshot]:
        if self._stack is None:
            raise RuntimeError("open the observer before collecting snapshots")
        now = time.monotonic()
        poll = now
        next_service_poll = now
        first_output = now + self.discovery_seconds
        output = first_output
        last_cpu = (now, time.process_time())
        over_cpu_budget = 0
        observations = GraphObservations()
        previous_nodes: set[str] = set()
        while stop is None or not stop.is_set():
            self._topics.drain_pumps()
            now = time.monotonic()
            # Keep reconciling subscriptions during initial discovery.
            if now >= poll or now >= output:
                graph = capture_graph(self._node, self.source_id)
                observations = _conditions(graph, observations, previous_nodes)
                previous_nodes = {node.fqn for node in graph.nodes}
                graph.observations = observations
                self._reader.update(graph)
                next_service_poll = now
                self._clock.update(graph)
                self._apply_commands(graph)
                self._topics.reconcile(
                    (endpoint for node in graph.nodes for endpoint in node.endpoints),
                    now,
                )
                self._executor.refresh_subscriptions()
                poll = now + 1
                if now >= output:
                    self._processes.update(graph, now)
                    graph.host = self._host.read()
                    graph.logs = self._logs.drain(graph)
                    graph.diagnostics = self._diagnostics.snapshot(now)
                    graph.tf = self._tf.snapshot(
                        now,
                        self._clock.now_ns,
                        {
                            endpoint.topic
                            for node in graph.nodes
                            for endpoint in node.endpoints
                            if endpoint.kind == "pub"
                            and endpoint.topic in {"/tf", "/tf_static"}
                        },
                    )
                    rates = self._topics.update_snapshot(graph, now)
                    cpu_time = time.process_time()
                    elapsed = now - last_cpu[0]
                    cpu = (
                        max(0.0, 100 * (cpu_time - last_cpu[1]) / elapsed)
                        if elapsed >= 1
                        else None
                    )
                    last_cpu = (now, cpu_time)
                    try:
                        rss = int(
                            Path("/proc/self/statm").read_text().split()[1]
                        ) * os.sysconf("SC_PAGE_SIZE")
                    except (OSError, ValueError, IndexError):
                        rss = None
                    bandwidth = sum(rates.values())
                    over_cpu_budget = (
                        over_cpu_budget + 1
                        if (cpu or 0) > self._budget.max_cpu_percent
                        else 0
                    )
                    overloaded = (
                        (rss or 0) > self._budget.max_memory_bytes
                        or bandwidth > self._budget.max_bandwidth_bytes_s
                    )
                    if overloaded or over_cpu_budget >= 3:
                        # CPU cost tracks callback volume. A silent subscription
                        # has no arrivals to shed, even when CPU remains high.
                        costs = (
                            rates
                            if overloaded
                            else {
                                topic.name: topic.windows[0].msg_count
                                for topic in graph.topics
                                if topic.windows
                            }
                        )
                        self._topics.demote(costs, cpu_only=not overloaded)
                        self._executor.refresh_subscriptions()
                        over_cpu_budget = 0
                    graph.monitoring = MonitoringState(
                        cpu_percent=cpu,
                        memory_bytes=rss,
                        bandwidth_bytes_s=bandwidth,
                        demoted_topics=sorted(self._topics.demoted),
                    )
                    yield graph
                    output = now + self.interval
            now = time.monotonic()
            if now >= next_service_poll or self._reader.response_ready():
                self._reader.pulse(now)
                self._executor.refresh_clients()
                next_service_poll = self._reader.next_poll(now)
            try:
                self._executor.spin_once(
                    timeout_sec=max(
                        0,
                        min(
                            _PUMP_DRAIN_INTERVAL,
                            min(poll, output, next_service_poll) - time.monotonic(),
                        ),
                    )
                )
            except ExternalShutdownException:
                return


def _controls(observer: LiveObserver) -> None:
    oversized = False
    for line in iter(lambda: sys.stdin.readline(_MAX_COMMAND_CHARS + 1), ""):
        if oversized:
            oversized = not line.endswith("\n")
            continue
        if len(line) > _MAX_COMMAND_CHARS:
            oversized = not line.endswith("\n")
            continue
        try:
            command = json.loads(line)
            operation = command.get("type")
            if operation == "set_monitor_mode":
                topic, mode = command["topic"], command["mode"]
                fields = command.get("fields", [])
                if (
                    isinstance(topic, str)
                    and isinstance(mode, str)
                    and isinstance(fields, list)
                    and all(isinstance(field, str) for field in fields)
                ):
                    observer.set_monitor_mode(
                        topic, cast(MonitorMode, mode), tuple(fields)
                    )
            elif operation == "fetch_params" and isinstance(command["node"], str):
                observer.fetch_params(command["node"])
        except (AttributeError, KeyError, ValueError, queue.Full):
            continue


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-id", default="local")
    parser.add_argument("--interval", type=float, default=1.0)
    parser.add_argument("--discovery-seconds", type=float, default=3.0)
    parser.add_argument("--control-stdin", action="store_true")
    parser.add_argument(
        "--once", action="store_true", help="exit after emitting the first snapshot"
    )
    args = parser.parse_args()
    try:
        observer = LiveObserver(
            source_id=args.source_id,
            interval=args.interval,
            discovery_seconds=args.discovery_seconds,
        )
    except ValueError as error:
        parser.error(str(error))
    try:
        with observer:
            if args.control_stdin:
                threading.Thread(
                    target=_controls, args=(observer,), daemon=True
                ).start()
            for snapshot in observer.snapshots():
                print(snapshot.model_dump_json(), flush=True)
                if args.once:
                    break
    except (KeyboardInterrupt, BrokenPipeError):
        return


if __name__ == "__main__":
    main()
