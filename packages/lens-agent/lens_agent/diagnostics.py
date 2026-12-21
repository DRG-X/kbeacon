"""Retain recent ROS component diagnostics without device identifiers."""

import re
from collections import OrderedDict
from collections.abc import Callable, Iterable
from datetime import datetime, timezone
from functools import partial
from itertools import islice
from typing import Protocol

from lens_core.models import (
    DIAGNOSTIC_TOPICS,
    MAX_DIAGNOSTIC_KEY,
    MAX_DIAGNOSTIC_MESSAGE,
    MAX_DIAGNOSTIC_NAME,
    MAX_DIAGNOSTIC_VALUE,
    MAX_DIAGNOSTIC_VALUES,
    MAX_DIAGNOSTICS_PER_TOPIC,
    DiagnosticLevel,
    DiagnosticStatus,
    DiagnosticTopic,
    DiagnosticValue,
)

_MAX_AGE_S = 30
_LEVELS: dict[int, DiagnosticLevel] = {0: "ok", 1: "warning", 2: "error", 3: "stale"}
_SECRET_KEY = re.compile(
    r"password|passwd|secret|credential|token|authorization|"
    r"(?:api|private|access)[ _-]*key",
    re.I,
)


class _KeyValue(Protocol):
    @property
    def key(self) -> str: ...

    @property
    def value(self) -> str: ...


class _Status(Protocol):
    @property
    def name(self) -> str: ...

    @property
    def level(self) -> bytes | int: ...

    @property
    def message(self) -> str: ...

    @property
    def values(self) -> Iterable[_KeyValue]: ...


class _Array(Protocol):
    @property
    def status(self) -> Iterable[_Status]: ...


class DiagnosticsCollector:
    """Keep 64 recently received names per topic for at most 30 elapsed seconds."""

    def __init__(self) -> None:
        self._latest: dict[
            DiagnosticTopic, OrderedDict[str, tuple[float, DiagnosticStatus]]
        ] = {topic: OrderedDict() for topic in DIAGNOSTIC_TOPICS}

    def listeners(self) -> dict[str, Callable[[_Array, float], None]]:
        return {topic: partial(self.receive, topic) for topic in DIAGNOSTIC_TOPICS}

    def receive(self, topic: DiagnosticTopic, message: _Array, arrival: float) -> None:
        statuses = self._latest[topic]
        received_at = datetime.now(timezone.utc)
        for item in islice(message.status, MAX_DIAGNOSTICS_PER_TOPIC):
            name = item.name
            if len(name) > MAX_DIAGNOSTIC_NAME or not name.strip():
                continue
            level = item.level
            if isinstance(level, bytes):
                level = level[0] if len(level) == 1 else -1
            values = [
                DiagnosticValue(
                    key=pair.key[:MAX_DIAGNOSTIC_KEY],
                    value="<redacted>"
                    if _SECRET_KEY.search(pair.key)
                    else pair.value[:MAX_DIAGNOSTIC_VALUE],
                )
                for pair in islice(item.values, MAX_DIAGNOSTIC_VALUES)
                if pair.key.strip()
            ]
            statuses[name] = (
                arrival,
                DiagnosticStatus(
                    topic=topic,
                    name=name,
                    level=_LEVELS.get(level, "unknown"),
                    message=item.message[:MAX_DIAGNOSTIC_MESSAGE],
                    received_at=received_at,
                    values=values,
                ),
            )
            statuses.move_to_end(name)
            if len(statuses) > MAX_DIAGNOSTICS_PER_TOPIC:
                statuses.popitem(last=False)

    def snapshot(self, now: float) -> list[DiagnosticStatus]:
        result = []
        for topic in DIAGNOSTIC_TOPICS:
            statuses = self._latest[topic]
            for name, (arrival, status) in sorted(statuses.items()):
                if now - arrival < _MAX_AGE_S:
                    result.append(status)
                else:
                    del statuses[name]
        return result
