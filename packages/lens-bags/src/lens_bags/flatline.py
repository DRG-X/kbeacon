"""Track bounded flat segments for fields explicitly expected to vary."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from math import isfinite

from lens_bags.fields import NumericField, _field_value

MIN_DURATION_NS = 5_000_000_000
MIN_SAMPLES = 5


@dataclass(slots=True)
class FlatSegment:
    first_ns: int
    last_ns: int
    value: float
    samples: int = 1

    @property
    def duration_ns(self) -> int:
        return self.last_ns - self.first_ns


class FlatlineChecks:
    def __init__(self, fields: Iterable[NumericField], gap_limits: Mapping[str, int]):
        self._by_topic: dict[str, list[NumericField]] = {}
        for field in fields:
            if field.topic in gap_limits:
                self._by_topic.setdefault(field.topic, []).append(field)
        self._gap_limits = gap_limits
        self._active: dict[NumericField, FlatSegment] = {}
        self._longest: dict[NumericField, FlatSegment] = {}

    def supports(self, topic: str) -> bool:
        return topic in self._by_topic

    def interrupt(self, topic: str) -> None:
        for field in self._by_topic.get(topic, ()):
            self._active.pop(field, None)

    def observe(self, topic: str, stamp_ns: int, message: object) -> None:
        for field in self._by_topic.get(topic, ()):
            try:
                value = _field_value(message, field.segments, preserve_integer=True)
            except (AttributeError, IndexError, OverflowError, TypeError, ValueError):
                self._active.pop(field, None)
                continue
            if not isfinite(value):
                self._active.pop(field, None)
                continue
            run = self._active.get(field)
            if (
                run is None
                or value != run.value
                or not 0 < stamp_ns - run.last_ns <= self._gap_limits[topic]
            ):
                self._active[field] = FlatSegment(stamp_ns, stamp_ns, value)
                continue
            run.last_ns = stamp_ns
            run.samples += 1
            if run.samples >= MIN_SAMPLES and run.duration_ns >= MIN_DURATION_NS:
                longest = self._longest.get(field)
                if longest is None or run.duration_ns > longest.duration_ns:
                    self._longest[field] = run

    def matches(self) -> Iterator[tuple[NumericField, FlatSegment]]:
        for field in sorted(self._longest, key=lambda item: item.selector):
            yield field, self._longest[field]
