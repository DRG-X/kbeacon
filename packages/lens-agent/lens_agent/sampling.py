"""Manage compatible ROS subscriptions and bounded topic samples."""

import array
import json
import math
import re
import time
from collections import deque
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from lens_core.models import (
    CLOCK_MESSAGE_TYPE,
    DIAGNOSTIC_MESSAGE_TYPE,
    DIAGNOSTIC_TOPICS,
    Endpoint,
    HeaderSample,
    MonitorMode,
    Snapshot,
    TopicSample,
)
from pydantic import JsonValue
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from rclpy.serialization import deserialize_message
from rclpy.subscription import Subscription
from rosidl_runtime_py.utilities import get_message

from lens_agent.metrics import WINDOW_SECONDS, TopicMeasurements
from lens_agent.observer import ObserverNode
from lens_agent.sample_pump import PumpCallbacks, SamplePump

try:
    from rclpy.event_handler import SubscriptionEventCallbacks
except ImportError:
    from rclpy.qos_event import SubscriptionEventCallbacks

_HEAVY_TYPES = {
    "sensor_msgs/msg/CompressedImage",
    "sensor_msgs/msg/Image",
    "sensor_msgs/msg/PointCloud2",
}
_TRANSIENT_TOPICS = {"/tf_static", "/map", "/robot_description", *DIAGNOSTIC_TOPICS}
_MAX_ACTIVE_TOPICS = 128
_MAX_SELECTIONS = 1024
_MAX_ECHO_BYTES = 4096
_INTERNAL_TYPES = {
    "/clock": CLOCK_MESSAGE_TYPE,
    "/parameter_events": "rcl_interfaces/msg/ParameterEvent",
    "/rosout": "rcl_interfaces/msg/Log",
    "/tf": "tf2_msgs/msg/TFMessage",
    "/tf_static": "tf2_msgs/msg/TFMessage",
    **{topic: DIAGNOSTIC_MESSAGE_TYPE for topic in DIAGNOSTIC_TOPICS},
}
_MAX_DESERIALIZED_BYTES = 64 * 1024
_PUMP_LIMITS = {"/clock": 256, "/tf": 64}
_FIELD_PATH = re.compile(
    r"[a-zA-Z][a-zA-Z_0-9]*(?:\[[0-9]{1,6}\])*(?:\.[a-zA-Z][a-zA-Z_0-9]*(?:\[[0-9]{1,6}\])*)*"
)
_PART = re.compile(r"[a-zA-Z][a-zA-Z_0-9]*|\d+")


def limited_json(value: Any, depth: int = 0) -> tuple[JsonValue, bool]:
    """Summarize arrays and nested ROS fields without forwarding binary data."""
    if value is None or isinstance(value, (bool, int)):
        return value, False
    if isinstance(value, float):
        return (value, False) if math.isfinite(value) else (None, True)
    if isinstance(value, str):
        return value[:256], len(value) > 256
    if isinstance(value, (bytes, bytearray, memoryview)):
        return {"bytes": len(value)}, True
    if depth >= 3:
        return None, True
    if isinstance(value, (Sequence, array.array)):
        if len(value) > 8:
            return {"elements": len(value)}, True
        items = [limited_json(item, depth + 1) for item in value]
        return [item for item, _ in items], any(omitted for _, omitted in items)
    field_types = getattr(type(value), "get_fields_and_field_types", None)
    if field_types is None:
        return None, True
    field_names = list(field_types())
    fields = {
        name: limited_json(getattr(value, name), depth + 1) for name in field_names[:12]
    }
    return (
        {name: item for name, (item, _) in fields.items()},
        len(field_names) > 12 or any(omitted for _, omitted in fields.values()),
    )


def validate_fields(fields: tuple[str, ...]) -> None:
    if len(fields) > 8 or any(
        len(path) > 128 or not _FIELD_PATH.fullmatch(path) for path in fields
    ):
        raise ValueError(
            "expected up to eight ROS field paths such as pose.position.x or rays[0]"
        )


def _read_field(message: Any, path: str) -> Any:
    value = message
    for part in _PART.findall(path):
        if part.isdecimal():
            if not isinstance(value, (Sequence, array.array)) or int(part) >= len(
                value
            ):
                raise LookupError(path)
            value = value[int(part)]
        else:
            fields = getattr(type(value), "get_fields_and_field_types", lambda: {})()
            if part not in fields:
                raise LookupError(path)
            value = getattr(value, part)
    return value


@dataclass(frozen=True)
class TopicSelection:
    mode: MonitorMode
    fields: tuple[str, ...] = ()


@dataclass
class _SubscriptionState:
    message_type: str
    selection: TopicSelection
    transient: bool
    reliable: bool
    measurements: TopicMeasurements
    subscription: Subscription | None = None
    samples: deque[TopicSample] = field(default_factory=lambda: deque(maxlen=2))
    next_sample: float = 0


class TopicSampler:
    def __init__(
        self,
        observer: ObserverNode,
        listeners: dict[str, Callable[[Any, float], None]],
        clock: Callable[[str], int | None],
        *,
        clock_reader: Callable[[bytes], bool] | None = None,
    ):
        self.observer = observer
        self.listeners = listeners
        self.clock = clock
        self._read_clock = clock_reader
        # LiveObserver dispatches these synchronous callbacks on one executor thread.
        self._callbacks = ReentrantCallbackGroup()
        self._pumps: dict[str, SamplePump] = {}
        self.selections: dict[str, TopicSelection] = {}
        self.active: dict[str, _SubscriptionState] = {}
        self.demoted: set[str] = set()

    def set_mode(self, topic: str, selection: TopicSelection) -> None:
        if topic not in self.selections and len(self.selections) >= _MAX_SELECTIONS:
            del self.selections[next(iter(self.selections))]
        self.selections[topic] = selection
        self.demoted.discard(topic)

    def reconcile(self, endpoints: Iterable[Endpoint], now: float) -> None:
        offered: dict[str, dict[str, Endpoint]] = {}
        for endpoint in endpoints:
            if endpoint.kind == "pub":
                offered.setdefault(endpoint.topic, {})[endpoint.gid] = endpoint
        current: dict[str, tuple[str, TopicSelection, bool, bool]] = {}
        for topic, endpoints in offered.items():
            types = {endpoint.type for endpoint in endpoints.values()}
            preferred = (
                _INTERNAL_TYPES.get(topic)
                if topic == "/clock" or topic in DIAGNOSTIC_TOPICS
                else None
            )
            if preferred is not None and preferred in types:
                message_type = preferred
            elif len(types) == 1:
                message_type = next(iter(types))
            else:
                continue
            selection = self.selections.get(topic)
            if selection is None:
                selection = TopicSelection(
                    "on_demand" if message_type in _HEAVY_TYPES else "rate_only"
                )
            if topic in self.demoted and topic not in self.listeners:
                continue
            if selection.mode in {"off", "on_demand"} and topic not in self.listeners:
                continue
            transient = topic in _TRANSIENT_TOPICS and all(
                endpoint.qos.durability == "transient_local"
                for endpoint in endpoints.values()
                if endpoint.type == message_type
            )
            # Fast DDS needs reliable reader QoS to retrieve already-published history.
            reliable = transient and all(
                endpoint.qos.reliability == "reliable"
                for endpoint in endpoints.values()
                if endpoint.type == message_type
            )
            current[topic] = (message_type, selection, transient, reliable)

        # Keep existing and explicitly requested subscriptions ahead of the default sampler.
        ordered = sorted(
            current,
            key=lambda topic: (
                topic not in self.listeners,
                topic not in self.selections,
                topic not in self.active,
                topic,
            ),
        )[:_MAX_ACTIVE_TOPICS]
        wanted = set(ordered)
        for topic, existing in list(self.active.items()):
            if topic not in wanted:
                self._unsubscribe(topic)
                continue
            message_type, selection, transient, reliable = current[topic]
            if (message_type, transient, reliable) != (
                existing.message_type,
                existing.transient,
                existing.reliable,
            ):
                self._unsubscribe(topic)
            elif existing.selection != selection:
                existing.selection = selection
                existing.next_sample = now
                existing.samples.clear()
                existing.measurements.headers.clear()
        for topic in ordered:
            if topic not in self.active:
                self._subscribe(topic, *current[topic], now)
        self.demoted.intersection_update(offered)

    def _subscribe(
        self,
        topic: str,
        message_type: str,
        selection: TopicSelection,
        transient: bool,
        reliable: bool,
        now: float,
    ) -> None:
        try:
            message_class = get_message(message_type)
            state = _SubscriptionState(
                message_type, selection, transient, reliable, TopicMeasurements(now)
            )

            def receive(payload: bytes) -> None:
                self.drain_pumps()
                self._receive(topic, state, message_class, payload, len(payload))

            pump_group = (
                PumpCallbacks()
                if topic in _PUMP_LIMITS and message_type == _INTERNAL_TYPES[topic]
                else None
            )
            state.subscription = self.observer.create_subscription(
                message_class,
                topic,
                receive,
                QoSProfile(
                    depth=5,
                    reliability=ReliabilityPolicy.RELIABLE
                    if reliable
                    else ReliabilityPolicy.BEST_EFFORT,
                    durability=DurabilityPolicy.TRANSIENT_LOCAL
                    if transient
                    else DurabilityPolicy.VOLATILE,
                ),
                callback_group=pump_group or self._callbacks,
                # Endpoint QoS is diagnosed from the graph. The observer's own
                # default incompatibility event adds an unused executor waitable.
                event_callbacks=SubscriptionEventCallbacks(use_default_callbacks=False),
                raw=True,
            )
        except (AttributeError, ImportError, RuntimeError, ValueError):
            # The observer may lack a discovered custom message package.
            return
        self.active[topic] = state
        if pump_group is not None:
            self._pumps[topic] = SamplePump(
                self.observer,
                state.subscription,
                pump_group,
                pending_limit=_PUMP_LIMITS[topic],
                payload_limit=_MAX_DESERIALIZED_BYTES,
            )

    def _receive(
        self,
        topic: str,
        state: _SubscriptionState,
        message_class: type,
        payload: bytes | None,
        size: int,
        *,
        arrival: float | None = None,
    ) -> None:
        if arrival is None:
            arrival = time.monotonic()
        state.measurements.receive(arrival, size)
        # A serialized Clock needs the encapsulation header and two 32-bit fields.
        if topic == "/clock" and state.message_type == CLOCK_MESSAGE_TYPE and size < 12:
            return
        listener = (
            self.listeners.get(topic)
            if _INTERNAL_TYPES.get(topic) == state.message_type
            else None
        )
        mode = state.selection.mode
        sample = (
            mode in {"field_sample", "header_latency"} and arrival >= state.next_sample
        )
        if sample:
            state.next_sample = arrival + (0.5 if mode == "field_sample" else 0.1)
        if (
            payload is None
            or size > _MAX_DESERIALIZED_BYTES
            or (mode == "field_sample" and state.message_type in _HEAVY_TYPES)
        ):
            if sample and mode == "field_sample":
                state.samples.append(
                    TopicSample(
                        ts=datetime.now(timezone.utc),
                        value={
                            "type": state.message_type,
                            "serialized_bytes": size,
                        },
                        truncated=True,
                    )
                )
            return
        if not sample and listener is None:
            return
        if (
            topic == "/clock"
            and not sample
            and listener is not None
            and self._read_clock is not None
            and self._read_clock(payload)
        ):
            return
        try:
            message = deserialize_message(payload, message_class)
        except Exception:
            # A malformed serialization or a changing type must not stop observation.
            return
        if listener is not None:
            listener(message, arrival)
        if not sample:
            return
        header = getattr(message, "header", None)
        stamp = getattr(header, "stamp", None)
        seconds = getattr(stamp, "sec", None)
        nanoseconds = getattr(stamp, "nanosec", None)
        frame_id = getattr(header, "frame_id", None)
        if isinstance(seconds, int) and isinstance(nanoseconds, int):
            state.measurements.headers.append(
                (
                    arrival,
                    HeaderSample(
                        frame_id=frame_id[:256] if isinstance(frame_id, str) else None,
                        stamp_ns=seconds * 1_000_000_000 + nanoseconds,
                        clock_ns=self.clock(topic),
                    ),
                )
            )
        if mode == "field_sample":
            value, truncated = self._sample_fields(message, state.selection.fields)
            encoded = json.dumps(value, ensure_ascii=True, separators=(",", ":"))
            if len(encoded) > _MAX_ECHO_BYTES:
                value = {"type": state.message_type, "serialized_bytes": size}
                truncated = True
            state.samples.append(
                TopicSample(
                    ts=datetime.now(timezone.utc), value=value, truncated=truncated
                )
            )

    @staticmethod
    def _sample_fields(message: Any, fields: tuple[str, ...]) -> tuple[JsonValue, bool]:
        if not fields:
            return limited_json(message)
        values: dict[str, JsonValue] = {}
        truncated = False
        for path in fields:
            try:
                values[path], omitted = limited_json(_read_field(message, path))
                truncated = truncated or omitted
            except LookupError:
                truncated = True
        return values, truncated

    def _unsubscribe(self, topic: str) -> None:
        if (pump := self._pumps.pop(topic, None)) is not None:
            pump.close()
        state = self.active.pop(topic)
        if state.subscription is not None:
            self.observer.destroy_subscription(state.subscription)

    def drain_pumps(self) -> None:
        # Apply the clock samples before evaluating transform evidence.
        for topic in _PUMP_LIMITS:
            pump = self._pumps.get(topic)
            if pump is None:
                continue
            state = self.active[topic]
            for arrival, size, payload in pump.drain():
                self._receive(
                    topic,
                    state,
                    pump.subscription.msg_type,
                    payload,
                    size,
                    arrival=arrival,
                )

    def close(self) -> None:
        for pump in self._pumps.values():
            pump.close()
        self._pumps.clear()

    def update_snapshot(self, graph: Snapshot, now: float) -> dict[str, float]:
        rates = {}
        for topic in graph.topics:
            state = self.active.get(topic.name)
            if state is None:
                continue
            mode = state.selection.mode
            if mode in {"off", "on_demand"}:
                rates[topic.name] = state.measurements.stats(
                    topic.name, mode, seconds=1, now=now, stamp=graph.ts
                ).bw_bytes_s
                continue
            topic.windows = [
                state.measurements.stats(
                    topic.name, mode, seconds=seconds, now=now, stamp=graph.ts
                )
                for seconds in WINDOW_SECONDS
            ]
            topic.stats = topic.windows[1]
            topic.samples = list(state.samples)
            state.samples.clear()
            rates[topic.name] = topic.windows[0].bw_bytes_s
        return rates

    def demote(self, costs: dict[str, float], *, cpu_only: bool = False) -> None:
        candidates = [
            topic
            for topic in costs
            if topic not in self.listeners
            and topic in self.active
            and not (
                cpu_only
                and (
                    not costs[topic]
                    or self.active[topic].message_type == "sensor_msgs/msg/LaserScan"
                )
            )
        ]
        if candidates:
            topic = max(candidates, key=costs.__getitem__)
            self.demoted.add(topic)
            self._unsubscribe(topic)
