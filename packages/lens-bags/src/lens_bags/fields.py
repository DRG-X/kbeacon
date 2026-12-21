"""Bounded min-max time-series sampling for numeric message fields."""

import math
import re
import struct
from collections import OrderedDict
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from numbers import Integral, Real
from pathlib import Path
from typing import cast

from lens_core.models import Contract
from rosbags.serde import SerdeError
from rosbags.typesys.base import TypesysError
from rosbags.typesys.store import Typestore

from lens_bags.messages import decoder
from lens_bags.reader import BagError, BagMessage, BagSource, read_records

_SEGMENT = re.compile(
    r"(?P<field>[A-Za-z][A-Za-z0-9_]*)(?P<indices>(?:\[[0-9]{1,10}\])*)"
)
_INDEX = re.compile(r"\[([0-9]{1,10})\]")


class SeriesPoint(Contract):
    timestamp_ns: int
    value: float


@dataclass(frozen=True, slots=True)
class NumericField:
    selector: str
    topic: str
    segments: tuple[str | int, ...]


def _parse_field(field: str) -> tuple[str, list[str | int]]:
    topic, separator, selector = field.partition(":")
    if (
        not topic.startswith("/")
        or not separator
        or not selector
        or len(selector) > 1_000
    ):
        raise BagError("Specify a field as /topic:message.field or /topic:values[0]")
    segments: list[str | int] = []
    for part in selector.split("."):
        match = _SEGMENT.fullmatch(part)
        if match is None:
            raise BagError(f"Invalid message field segment: {part}")
        segments.append(match["field"])
        segments.extend(int(item) for item in _INDEX.findall(match["indices"]))
    return topic, segments


def numeric_fields(fields: Sequence[str]) -> tuple[NumericField, ...]:
    if isinstance(fields, str) or not 1 <= len(fields) <= 64:
        raise BagError("Select between one and 64 numeric fields")
    if len(fields) != len(set(fields)):
        raise BagError("Numeric field selectors must be unique")
    selected = []
    for selector in fields:
        topic, segments = _parse_field(selector)
        selected.append(NumericField(selector, topic, tuple(segments)))
    return tuple(selected)


def _field_value(
    message: object, segments: Sequence[str | int], *, preserve_integer: bool = False
) -> float:
    value = message
    for item in segments:
        if isinstance(item, str):
            value = getattr(value, item)
        else:
            value = cast("list[object]", value)[item]
    if isinstance(value, str | bytes | bytearray | bool):
        raise TypeError("Field value is not numeric")
    if preserve_integer:
        if not isinstance(value, Real):
            raise TypeError("Field value is not numeric")
        if isinstance(value, Integral):
            return int(value)
    return float(cast("float", value))


def read_numeric_rows(
    source: BagSource,
    fields: Sequence[NumericField],
    start: int,
    end: int,
    ros_distro: str | None,
    workspace: Path | None,
    *,
    on_issue: Callable[[str, str], None] | None = None,
    check_cancelled: Callable[[], None] | None = None,
) -> Iterator[tuple[int, str, list[float | None]]]:
    """Decode selected numeric fields in one pass over the recording."""
    by_topic: dict[str, list[tuple[int, NumericField]]] = {}
    for position, item in enumerate(fields):
        by_topic.setdefault(item.topic, []).append((position, item))
    topic = next(iter(by_topic)) if len(by_topic) == 1 else None
    stores: OrderedDict[tuple[str, str, str, str], Typestore] = OrderedDict()
    for record in read_records(source, topic=topic, start_ns=start, end_ns=end):
        if check_cancelled is not None:
            check_cancelled()
        if not isinstance(record, BagMessage):
            continue
        channel = record.channel
        selected = by_topic.get(channel.topic)
        if selected is None:
            continue
        key = (
            channel.msgtype,
            channel.encoding,
            channel.schema_encoding,
            channel.schema,
        )
        try:
            if key not in stores:
                if len(stores) == 8:
                    stores.popitem(last=False)
                stores[key] = decoder(channel, ros_distro, workspace)
            stores.move_to_end(key)
            message = stores[key].deserialize_cdr(record.data, channel.msgtype)
        except (
            SerdeError,
            TypesysError,
            struct.error,
            AssertionError,
            ValueError,
            IndexError,
        ) as exc:
            detail = f"Unable to decode {channel.topic} at {record.log_ns} ns: {exc}"
            if on_issue is None:
                raise BagError(detail) from exc
            for _, item in selected:
                on_issue(item.selector, detail)
            continue
        values: list[float | None] = [None] * len(fields)
        for position, item in selected:
            try:
                value = _field_value(message, item.segments)
            except (
                AttributeError,
                TypeError,
                ValueError,
                IndexError,
                OverflowError,
            ) as exc:
                detail = (
                    f"Cannot read numeric field {item.selector} at {record.log_ns} ns"
                )
                if on_issue is None:
                    raise BagError(detail) from exc
                on_issue(item.selector, detail)
                continue
            if math.isfinite(value):
                values[position] = value
        yield record.log_ns, channel.topic, values


def read_series(
    source: BagSource,
    field: str,
    start: int,
    end: int,
    limit: int,
    ros_distro: str | None,
    workspace: Path | None,
) -> list[SeriesPoint]:
    bucket_count = limit // 2
    buckets: dict[int, tuple[tuple[int, float], tuple[int, float]]] = {}
    fields = numeric_fields((field,))
    for timestamp, _, (value,) in read_numeric_rows(
        source, fields, start, end, ros_distro, workspace
    ):
        if value is None:
            continue
        bucket = (timestamp - start) * bucket_count // (end - start)
        point = (timestamp, value)
        low, high = buckets.get(bucket, (point, point))
        if (value, timestamp) < (low[1], low[0]):
            low = point
        if (value, -timestamp) > (high[1], -high[0]):
            high = point
        buckets[bucket] = (low, high)
    return [
        SeriesPoint(timestamp_ns=timestamp, value=value)
        for bucket in sorted(buckets)
        for timestamp, value in sorted(set(buckets[bucket]))
    ]
