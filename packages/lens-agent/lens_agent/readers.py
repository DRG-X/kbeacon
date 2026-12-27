"""Read ROS logs, clock and node state through passive subscriptions and read-only calls."""

from __future__ import annotations

import re
import time
from collections import OrderedDict, deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from struct import Struct
from typing import TYPE_CHECKING, Literal

from lens_core.models import (
    CLOCK_MESSAGE_TYPE,
    ClockJump,
    ClockState,
    CodeRef,
    LogEntry,
    NodeParameter,
    Snapshot,
)
from lifecycle_msgs.srv import GetState
from rcl_interfaces.srv import GetParameters, ListParameters
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.parameter import Parameter, parameter_value_to_python

from lens_agent.observer import ObserverNode
from lens_agent.refresh import PERIOD, first_delay
from lens_agent.sampling import limited_json

if TYPE_CHECKING:
    from rcl_interfaces.msg import Log, ParameterEvent, ParameterValue
    from rclpy.client import Client
    from rclpy.task import Future
    from rosgraph_msgs.msg import Clock

EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_SECRET_PARAMETER = re.compile(
    r"password|secret|credential|token|api[_-]?key|private[_-]?key", re.I
)
_LEVELS: dict[int, Literal["debug", "info", "warning", "error", "fatal"]] = {
    10: "debug",
    20: "info",
    30: "warning",
    40: "error",
    50: "fatal",
}
_MAX_LOGS_PER_SNAPSHOT = 128
_LIMIT_PARAMETERS = 128
_MAX_CALLS = 4
_MAX_CLIENTS = 16
_SERVICE_TIMEOUT = 2.0
_SERVICE_DISCOVERY_POLL = 0.04
_OBSERVED_SERVICES = {
    "list_parameters": "rcl_interfaces/srv/ListParameters",
    "get_parameters": "rcl_interfaces/srv/GetParameters",
    "get_state": "lifecycle_msgs/srv/GetState",
}
_CLOCK_CDR = {b"\x00\x00\x00\x00": Struct(">iI"), b"\x00\x01\x00\x00": Struct("<iI")}


class RosoutReader:
    def __init__(self) -> None:
        self._logs: deque[Log] = deque(maxlen=_MAX_LOGS_PER_SNAPSHOT)

    def receive(self, message: Log, _arrival: float) -> None:
        if not message.name.endswith("_lens_agent"):
            self._logs.append(message)

    def drain(self, snapshot: Snapshot) -> list[LogEntry]:
        names = {
            name.strip("/").replace("/", "."): name
            for name in (
                *snapshot.observations.disappeared_since,
                *(node.fqn for node in snapshot.nodes),
            )
        }
        logs = [
            LogEntry(
                ts=EPOCH
                + timedelta(
                    seconds=message.stamp.sec,
                    microseconds=message.stamp.nanosec // 1000,
                ),
                node=names.get(message.name, message.name[:256]),
                level=_LEVELS.get(message.level, "unknown"),
                message=message.msg[:2048],
                source_anchor=CodeRef(
                    file=message.file[:1024],
                    line=message.line,
                    col=1,
                    snippet="",
                    confidence=1,
                )
                if message.file and message.line
                else None,
            )
            for message in self._logs
        ]
        self._logs.clear()
        return logs


class ClockReader:
    def __init__(self) -> None:
        self._sim_ns: int | None = None
        self._backward_jump: ClockJump | None = None
        self._sim_topics: set[str] = set()
        self._mixed_topics: set[str] = set()

    def receive(self, message: Clock, _arrival: float) -> None:
        self._receive_time(message.clock.sec, message.clock.nanosec)

    def receive_serialized(self, payload: bytes) -> bool:
        """Read a fixed-width CDR1 clock tick, leaving other formats to rclpy."""
        if len(payload) != 12 or (fields := _CLOCK_CDR.get(payload[:4])) is None:
            return False
        self._receive_time(*fields.unpack_from(payload, 4))
        return True

    def _receive_time(self, seconds: int, nanoseconds: int) -> None:
        next_ns = seconds * 1_000_000_000 + nanoseconds
        if self._sim_ns is not None and next_ns < self._sim_ns:
            self._backward_jump = ClockJump(
                previous_ns=str(self._sim_ns),
                current_ns=str(next_ns),
                observed_at=datetime.now(timezone.utc),
            )
        self._sim_ns = next_ns

    def update(self, snapshot: Snapshot) -> None:
        publishers: dict[str, set[bool | None]] = {}
        present = False
        sim_nodes = set()
        wall_nodes = set()
        for node in snapshot.nodes:
            use_sim_time = next(
                (p.value for p in node.parameters if p.name == "use_sim_time"), None
            )
            mode = use_sim_time if isinstance(use_sim_time, bool) else None
            if mode is True:
                sim_nodes.add(node.fqn)
            elif mode is False:
                wall_nodes.add(node.fqn)
            for endpoint in node.endpoints:
                if endpoint.kind == "pub":
                    publishers.setdefault(endpoint.topic, set()).add(mode)
                    present |= (
                        endpoint.topic == "/clock"
                        and endpoint.type == CLOCK_MESSAGE_TYPE
                    )
        self._sim_topics = {
            topic for topic, modes in publishers.items() if modes == {True}
        }
        self._mixed_topics = {
            topic
            for topic, modes in publishers.items()
            if (True in modes and modes != {True}) or (present and None in modes)
        }
        if not present:
            self._sim_ns = None
            self._backward_jump = None
        snapshot.clock = ClockState(
            sim_time_nodes=sorted(sim_nodes),
            system_time_nodes=sorted(wall_nodes),
            clock_publisher=snapshot.clock.clock_publisher,
            clock_present=present,
            backward_jump=self._backward_jump,
        )

    def now_ns(self, topic: str) -> int | None:
        if topic in self._mixed_topics:
            return None
        return self._sim_ns if topic in self._sim_topics else time.time_ns()


@dataclass
class _Call:
    client: Client
    future: Future | None
    deadline: float
    request: object
    names: tuple[str, ...] = ()


_Operation = Literal["list", "get", "lifecycle"]
_SERVICE_SUFFIX: dict[_Operation, str] = {
    "list": "list_parameters",
    "get": "get_parameters",
    "lifecycle": "get_state",
}


_PARAMETER_SERVICES = {"list_parameters", "get_parameters"}


class _PendingServiceCallbacks(ReentrantCallbackGroup):
    """Keep unused service handles out of the observer's executor wait set."""

    def __init__(self) -> None:
        super().__init__()
        self.submitted: set[Client] = set()

    def can_execute(self, entity) -> bool:
        return entity in self.submitted


class NodeReader:
    """Maintain parameter values and lifecycle state with at most four live service calls."""

    def __init__(self, observer: ObserverNode):
        self._observer = observer
        self._callbacks = _PendingServiceCallbacks()
        self._services: dict[str, set[str]] = {}
        self._schedule: list[tuple[str, bool, bool]] = []
        self._parameters: dict[str, dict[str, NodeParameter]] = {}
        self._lifecycle: dict[str, str] = {}
        self._timeouts: dict[str, int] = {}
        self._due: dict[tuple[str, str], float] = {}
        self._clients: OrderedDict[tuple[str, _Operation], Client] = OrderedDict()
        self._pending: dict[tuple[str, _Operation], _Call] = {}

    @staticmethod
    def _value(name: str, value: ParameterValue) -> NodeParameter | None:
        try:
            type_name = Parameter.Type(value.type).name.lower()
            raw = parameter_value_to_python(value)
        except (TypeError, ValueError):
            return None
        sanitized = (
            "<redacted>" if _SECRET_PARAMETER.search(name) else limited_json(raw)[0]
        )
        return NodeParameter(name=name, value=sanitized, type=type_name)

    def receive(self, event: ParameterEvent, _arrival: float) -> None:
        if event.node not in self._services or event.node not in self._parameters:
            return
        values = self._parameters[event.node]
        for change in [*event.new_parameters, *event.changed_parameters][
            :_LIMIT_PARAMETERS
        ]:
            if len(values) >= _LIMIT_PARAMETERS and change.name not in values:
                continue
            parameter = self._value(change.name, change.value)
            if parameter is not None:
                values[change.name] = parameter
        for deletion in event.deleted_parameters[:_LIMIT_PARAMETERS]:
            values.pop(deletion.name, None)

    def refresh(self, node: str) -> None:
        if node in self._services:
            self._due[(node, "parameters")] = 0.0

    def update(self, snapshot: Snapshot) -> None:
        self._services.clear()
        self._schedule.clear()
        for node in snapshot.nodes:
            prefix = f"{node.fqn}/"
            services = {
                suffix
                for service in node.services
                if service.name.startswith(prefix)
                and (suffix := service.name[len(prefix) :]) in _OBSERVED_SERVICES
                and _OBSERVED_SERVICES[suffix] in service.types
            }
            self._services[node.fqn] = services
        for node, services in self._services.items():
            parameters = _PARAMETER_SERVICES <= services
            lifecycle = "get_state" in services
            if parameters or lifecycle:
                self._schedule.append((node, parameters, lifecycle))
        for cache in (self._parameters, self._lifecycle):
            for removed in cache.keys() - self._services.keys():
                del cache[removed]
        for node in tuple(self._timeouts):
            if not _PARAMETER_SERVICES <= self._services.get(node, set()):
                del self._timeouts[node]
        for node in snapshot.nodes:
            node.parameters = list(self._parameters.get(node.fqn, {}).values())
            node.lifecycle_state = self._lifecycle.get(node.fqn)
        snapshot.observations.parameter_service_timeouts = dict(self._timeouts)
        for key in list(self._due):
            if key[0] not in self._services:
                del self._due[key]
        for key in tuple(self._clients):
            node, operation = key
            if key not in self._pending and _SERVICE_SUFFIX[
                operation
            ] not in self._services.get(node, ()):
                self._observer.destroy_client(self._clients.pop(key))

    def pulse(self, now: float) -> None:
        for key, call in list(self._pending.items()):
            node, operation = key
            if _SERVICE_SUFFIX[operation] not in self._services.get(node, ()):
                self._finish(key, call)
            elif call.future is not None and call.future.done():
                try:
                    result = call.future.result()
                except Exception:
                    result = None
                self._finish(key, call, reuse=result is not None)
                if result is None:
                    self._failed(node, operation, now)
                    continue
                self._apply(node, operation, call, result, now)
            elif now >= call.deadline:
                self._finish(key, call)
                self._failed(node, operation, now, timed_out=call.future is not None)
            elif call.future is None:
                try:
                    if call.client.service_is_ready():
                        call.future = call.client.call_async(call.request)
                        self._callbacks.submitted.add(call.client)
                        call.deadline = now + _SERVICE_TIMEOUT
                except RuntimeError:
                    self._finish(key, call)
                    self._failed(node, operation, now)
        if len(self._pending) >= _MAX_CALLS:
            return
        busy = {node for node, _ in self._pending}
        for node, parameters, lifecycle in self._schedule:
            if node in busy:
                continue
            if parameters and self._due.get((node, "parameters"), 0) <= now:
                self._start(node, "list", now)
            elif lifecycle and self._due.get((node, "lifecycle"), 0) <= now:
                self._start(node, "lifecycle", now)
            if len(self._pending) >= _MAX_CALLS:
                break

    def response_ready(self) -> bool:
        return any(
            call.future is not None and call.future.done()
            for call in self._pending.values()
        )

    def next_poll(self, now: float) -> float:
        deadline = min(
            (
                call.deadline
                if call.future is not None
                else min(call.deadline, now + _SERVICE_DISCOVERY_POLL)
                for call in self._pending.values()
            ),
            default=float("inf"),
        )
        if len(self._pending) >= _MAX_CALLS:
            return deadline
        busy = {node for node, _ in self._pending}
        for node, parameters, lifecycle in self._schedule:
            if node in busy:
                continue
            if parameters:
                deadline = min(deadline, self._due.get((node, "parameters"), 0))
            if lifecycle:
                deadline = min(deadline, self._due.get((node, "lifecycle"), 0))
        return deadline

    def _start(
        self, node: str, operation: _Operation, now: float, names: tuple[str, ...] = ()
    ) -> None:
        if operation == "list":
            service_type, request = ListParameters, ListParameters.Request()
        elif operation == "get":
            service_type, request = (
                GetParameters,
                GetParameters.Request(names=list(names)),
            )
        else:
            service_type, request = GetState, GetState.Request()
        key = node, operation
        client = self._clients.get(key)
        if client is None:
            if len(self._clients) >= _MAX_CLIENTS:
                # A new call starts with fewer than _MAX_CALLS pending, so there
                # is always an idle handle to evict from a full cache.
                oldest_idle = next(
                    key for key in self._clients if key not in self._pending
                )
                self._observer.destroy_client(self._clients.pop(oldest_idle))
            try:
                client = self._observer.create_client(
                    service_type,
                    f"{node}/{_SERVICE_SUFFIX[operation]}",
                    callback_group=self._callbacks,
                )
            except RuntimeError:
                self._failed(node, operation, now)
                return
            self._clients[key] = client
        self._clients.move_to_end(key)
        self._pending[key] = _Call(
            client=client,
            future=None,
            deadline=now + _SERVICE_TIMEOUT,
            request=request,
            names=names,
        )

    def _finish(
        self, key: tuple[str, _Operation], call: _Call, *, reuse: bool = False
    ) -> None:
        del self._pending[key]
        self._callbacks.submitted.discard(call.client)
        if call.future is not None and not call.future.done():
            call.future.cancel()
        if not reuse:
            self._observer.destroy_client(self._clients.pop(key))

    def _failed(
        self, node: str, operation: _Operation, now: float, *, timed_out: bool = False
    ) -> None:
        if operation == "lifecycle":
            self._due[(node, "lifecycle")] = now + 1.0
        else:
            if timed_out:
                self._timeouts[node] = self._timeouts.get(node, 0) + 1
            else:
                self._timeouts.pop(node, None)
            self._due[(node, "parameters")] = now + 2.0

    def _store_parameters(
        self, node: str, values: dict[str, NodeParameter], now: float
    ) -> None:
        delay = (
            PERIOD if node in self._parameters else first_delay(node, self._schedule)
        )
        self._parameters[node] = values
        self._timeouts.pop(node, None)
        self._due[(node, "parameters")] = now + delay

    def _apply(
        self, node: str, operation: _Operation, call: _Call, result, now: float
    ) -> None:
        if operation == "list":
            names = tuple(
                sorted(
                    result.result.names, key=lambda name: (name != "use_sim_time", name)
                )[:_LIMIT_PARAMETERS]
            )
            if names:
                self._start(node, "get", now, names)
            else:
                self._store_parameters(node, {}, now)
        elif operation == "get":
            values = {}
            for name, value in zip(call.names, result.values):
                parameter = self._value(name, value)
                if parameter is not None:
                    values[name] = parameter
            self._store_parameters(node, values, now)
        else:
            self._lifecycle[node] = result.current_state.label
            self._due[(node, "lifecycle")] = now + 1.0

    def close(self) -> None:
        for key, call in list(self._pending.items()):
            self._finish(key, call)
        while self._clients:
            _, client = self._clients.popitem()
            self._observer.destroy_client(client)
