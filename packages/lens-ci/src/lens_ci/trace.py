"""Read ROS 2 userspace CTF traces through the optional Babeltrace 2 bindings."""

import importlib
import os
import sys
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from lens_core.models import Contract

MAX_TRACE_EVENTS = 1_000_000
DEFAULT_TRACE_EVENTS = 100_000
_EXECUTOR_EVENTS = {
    "rclcpp_executor_get_next_ready",
    "rclcpp_executor_wait_for_work",
    "rclcpp_executor_execute",
}
_ENDPOINT_EVENTS = {"rcl_publisher_init", "rcl_subscription_init"}
_MESSAGE_EVENTS = {"rmw_publish", "rmw_take"}
_CALLBACK_EVENTS = {"rclcpp_callback_register", "callback_start", "callback_end"}
_EVENTS = _EXECUTOR_EVENTS | _ENDPOINT_EVENTS | _MESSAGE_EVENTS | _CALLBACK_EVENTS
_PAYLOAD_FIELDS = (
    "callback",
    "handle",
    "is_intra_process",
    "rmw_publisher_handle",
    "rmw_subscription_handle",
    "source_timestamp",
    "symbol",
    "taken",
    "timeout",
    "timestamp",
    "topic_name",
)


@dataclass(frozen=True)
class _Event:
    name: str
    timestamp_ns: int = 0
    pid: int | None = None
    tid: int | None = None
    payload: dict[str, int | str] = field(default_factory=dict)

    def number(self, name: str) -> int | None:
        value = self.payload.get(name)
        return value if isinstance(value, int) else None

    def string(self, name: str) -> str | None:
        value = self.payload.get(name)
        return value if isinstance(value, str) else None


class CallbackSpan(Contract):
    pid: int
    tid: int
    handle: int
    symbol: str | None
    intra_process: bool | None
    start_ns: int
    end_ns: int
    duration_ns: int


class ExecutorEvent(Contract):
    timestamp_ns: int
    pid: int | None
    tid: int | None
    kind: Literal["ready", "wait", "execute"]
    handle: int | None = None
    timeout_ns: int | None = None


class MessageObservation(Contract):
    timestamp_ns: int
    pid: int | None
    tid: int | None
    kind: Literal["publish", "take"]
    topic: str | None
    rmw_handle: int | None
    source_timestamp_ns: int | None


class MessageFlow(Contract):
    """Indexes into the observations from this filesystem trace."""

    publication: int
    take: int
    elapsed_ns: int


class TraceTimeline(Contract):
    source: str
    event_count: int
    callback_spans: list[CallbackSpan]
    unpaired_callback_events: int
    executor_events: list[ExecutorEvent]
    message_observations: list[MessageObservation]
    message_flows: list[MessageFlow]
    ambiguous_takes: int
    unlinked_takes: int
    discard_notifications: int


class DeepTraceReport(Contract):
    timelines: list[TraceTimeline]


def _scope(event: _Event, handle: int | None) -> tuple[int, int] | None:
    if event.pid is None or handle is None:
        return None
    return event.pid, handle


def _executor(event: _Event) -> ExecutorEvent:
    kind: Literal["ready", "wait", "execute"] = "ready"
    if event.name == "rclcpp_executor_wait_for_work":
        kind = "wait"
    elif event.name == "rclcpp_executor_execute":
        kind = "execute"
    return ExecutorEvent(
        timestamp_ns=event.timestamp_ns,
        pid=event.pid,
        tid=event.tid,
        kind=kind,
        handle=event.number("handle"),
        timeout_ns=event.number("timeout"),
    )


def _message(
    event: _Event, topics: dict[tuple[str, int, int], str]
) -> MessageObservation:
    kind: Literal["publish", "take"] = (
        "publish" if event.name == "rmw_publish" else "take"
    )
    endpoint = "publisher" if kind == "publish" else "subscription"
    handle = event.number(f"rmw_{endpoint}_handle")
    key = _scope(event, handle)
    return MessageObservation(
        timestamp_ns=event.timestamp_ns,
        pid=event.pid,
        tid=event.tid,
        kind=kind,
        topic=topics.get((endpoint, *key)) if key is not None else None,
        rmw_handle=handle,
        source_timestamp_ns=event.number(
            "timestamp" if kind == "publish" else "source_timestamp"
        ),
    )


def _link_messages(
    messages: list[MessageObservation], discarded: bool
) -> tuple[list[MessageFlow], int, int]:
    publications: dict[tuple[str, int], list[int]] = defaultdict(list)
    for index, message in enumerate(messages):
        if (
            message.kind == "publish"
            and message.topic
            and message.source_timestamp_ns is not None
            and message.source_timestamp_ns > 0
        ):
            publications[message.topic, message.source_timestamp_ns].append(index)

    flows: list[MessageFlow] = []
    ambiguous = unlinked = 0
    for index, message in enumerate(messages):
        if message.kind != "take":
            continue
        if discarded or not message.topic or not message.source_timestamp_ns:
            unlinked += 1
            continue
        candidates = publications.get((message.topic, message.source_timestamp_ns), [])
        if len(candidates) > 1:
            ambiguous += 1
        elif (
            candidates and messages[candidates[0]].timestamp_ns <= message.timestamp_ns
        ):
            publication = candidates[0]
            flows.append(
                MessageFlow(
                    publication=publication,
                    take=index,
                    elapsed_ns=message.timestamp_ns
                    - messages[publication].timestamp_ns,
                )
            )
        else:
            unlinked += 1
    return flows, ambiguous, unlinked


def _summarize(source: str, events: Iterable[_Event]) -> TraceTimeline:
    event_count = unpaired = discards = 0
    symbols: dict[tuple[int, int], str] = {}
    topics: dict[tuple[str, int, int], str] = {}
    active: dict[tuple[int, int], list[tuple[_Event, str | None]]] = {}
    spans: list[CallbackSpan] = []
    executor: list[ExecutorEvent] = []
    messages: list[MessageObservation] = []
    for event in events:
        if event.name == "discarded":
            discards += 1
            unpaired += sum(len(stack) for stack in active.values())
            active.clear()
            symbols.clear()
            topics.clear()
            continue
        event_count += 1
        if event.name in _EXECUTOR_EVENTS:
            executor.append(_executor(event))
        elif event.name in _ENDPOINT_EVENTS:
            endpoint = (
                "publisher" if event.name == "rcl_publisher_init" else "subscription"
            )
            key = _scope(event, event.number(f"rmw_{endpoint}_handle"))
            topic = event.string("topic_name")
            if key is not None and topic:
                topics[(endpoint, *key)] = topic
        elif event.name == "rmw_publish" or (
            event.name == "rmw_take" and event.number("taken") == 1
        ):
            messages.append(_message(event, topics))
        elif event.name in _CALLBACK_EVENTS:
            handle = event.number("callback")
            if event.name == "rclcpp_callback_register":
                symbol = event.string("symbol")
                key = _scope(event, handle)
                if key is not None and symbol:
                    symbols[key] = symbol
                continue
            if event.pid is None or event.tid is None or handle is None:
                unpaired += 1
                continue
            thread_key = event.pid, event.tid
            if event.name == "callback_start":
                active.setdefault(thread_key, []).append(
                    (event, symbols.get((event.pid, handle)))
                )
                continue
            stack = active.get(thread_key)
            if not stack:
                unpaired += 1
                continue
            if stack[-1][0].number("callback") != handle:
                unpaired += len(stack) + 1
                del active[thread_key]
                continue
            start, symbol = stack.pop()
            if not stack:
                del active[thread_key]
            if event.timestamp_ns < start.timestamp_ns:
                unpaired += 2
                continue
            intra = start.number("is_intra_process")
            spans.append(
                CallbackSpan(
                    pid=event.pid,
                    tid=event.tid,
                    handle=handle,
                    symbol=symbol,
                    intra_process=bool(intra) if intra in (0, 1) else None,
                    start_ns=start.timestamp_ns,
                    end_ns=event.timestamp_ns,
                    duration_ns=event.timestamp_ns - start.timestamp_ns,
                )
            )
    flows, ambiguous, unlinked = _link_messages(messages, discarded=discards > 0)
    return TraceTimeline(
        source=source,
        event_count=event_count,
        callback_spans=sorted(spans, key=lambda span: span.start_ns),
        unpaired_callback_events=unpaired
        + sum(len(stack) for stack in active.values()),
        executor_events=executor,
        message_observations=messages,
        message_flows=flows,
        ambiguous_takes=ambiguous,
        unlinked_takes=unlinked,
        discard_notifications=discards,
    )


def _number_field(structure, name: str) -> int | None:
    if structure is None or name not in structure:
        return None
    return int(structure[name])


def _payload(structure) -> dict[str, int | str]:
    if structure is None:
        return {}
    return {
        name: str(structure[name])
        if name in {"symbol", "topic_name"}
        else int(structure[name])
        for name in _PAYLOAD_FIELDS
        if name in structure
    }


def _ctf_paths(path: Path) -> Iterator[Path]:
    if not path.is_dir():
        raise ValueError("trace must be a local CTF directory")
    for directory, subdirectories, files in os.walk(path):
        subdirectories.sort()
        if "metadata" in files:
            ctf_path = Path(directory)
            if any(entry.is_symlink() for entry in ctf_path.iterdir()):
                raise ValueError("CTF stream directories must not contain symlinks")
            yield ctf_path
            subdirectories.clear()


def import_trace(
    path: Path, maximum_events: int = DEFAULT_TRACE_EVENTS
) -> DeepTraceReport:
    """Import a CTF directory or an LTTng session tree without starting tracing."""
    if not sys.platform.startswith("linux"):
        raise ValueError("CTF trace import is available on Linux")
    if not 1 <= maximum_events <= MAX_TRACE_EVENTS:
        raise ValueError(f"maximum events must be between 1 and {MAX_TRACE_EVENTS}")
    try:
        bt2 = importlib.import_module("bt2")
    except ImportError as error:
        raise ValueError(
            "CTF trace import requires Babeltrace 2 Python bindings (python3-bt2) "
            "visible to the lens Python interpreter"
        ) from error

    remaining = maximum_events

    def read(component) -> Iterator[_Event]:
        nonlocal remaining
        for message in bt2.TraceCollectionMessageIterator(component):
            if isinstance(
                message,
                (bt2._DiscardedEventsMessageConst, bt2._DiscardedPacketsMessageConst),
            ):
                yield _Event("discarded")
                continue
            if not isinstance(message, bt2._EventMessageConst):
                continue
            remaining -= 1
            if remaining < 0:
                raise ValueError(f"CTF trace exceeds {maximum_events} events")
            event = message.event
            if not event.name.startswith("ros2:"):
                continue
            name = event.name.removeprefix("ros2:")
            if name not in _EVENTS:
                continue
            if event.stream.cls.default_clock_class is None:
                raise ValueError("ROS 2 CTF events require a recorded default clock")
            context = event.common_context_field
            yield _Event(
                name=name,
                timestamp_ns=message.default_clock_snapshot.ns_from_origin,
                pid=_number_field(context, "vpid"),
                tid=_number_field(context, "vtid"),
                payload=_payload(event.payload_field),
            )

    timelines = []
    try:
        for ctf_path in _ctf_paths(path):
            component = bt2.ComponentSpec.from_named_plugin_and_component_class(
                "ctf", "fs", {"inputs": [str(ctf_path.resolve())]}
            )
            source = ctf_path.relative_to(path).as_posix()
            timelines.append(_summarize(source, read(component)))
    except bt2._Error as error:
        raise ValueError("Babeltrace 2 could not decode the local CTF trace") from error
    if not timelines:
        raise ValueError("no CTF metadata was found in the trace directory")
    return DeepTraceReport(timelines=timelines)
