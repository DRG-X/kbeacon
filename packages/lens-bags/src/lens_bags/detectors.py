"""Deterministic diagnostics with timestamped evidence for recorded ROS 2 data."""

from __future__ import annotations

import math
import struct
from collections import Counter
from collections.abc import Collection, Iterator
from dataclasses import fields, is_dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np
from lens_core.models import Evidence, Finding, Fix
from pydantic import JsonValue
from rosbags.interfaces import Nodetype
from rosbags.serde import SerdeError
from rosbags.typesys.base import TypesysError
from rosbags.typesys.store import Typestore

from lens_bags.fields import NumericField
from lens_bags.flatline import MIN_DURATION_NS, MIN_SAMPLES, FlatlineChecks
from lens_bags.messages import decoder
from lens_bags.reader import BagChannel, BagError, BagMessage, BagSource, read_records
from lens_bags.signal_checks import CLOCK_TYPE, SignalAnomaly, SignalChecks

if TYPE_CHECKING:
    from duckdb import DuckDBPyConnection

    from lens_bags.index import BagSummary

RULESET_VERSION = "6"
_SECOND = 1_000_000_000
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
_VERSIONED_DETAILS = {
    "BAG-001": (
        "Long topic gap",
        "Check the publisher and recorder around this range.",
    ),
    "BAG-002": (
        "Sustained change in topic rate",
        "Compare recorder load and publisher logs near the transition.",
    ),
    "BAG-003": (
        "Timestamp inconsistency",
        "Check message stamp sources and recording clock alignment.",
    ),
    "BAG-004": (
        "Non-finite numeric message field",
        "Inspect the source sensor or driver output.",
    ),
    "BAG-005": (
        "Pose or covariance discontinuity",
        "Inspect localization inputs, frame conventions and clock alignment.",
    ),
    "BAG-006": (
        "Recorded transform discontinuity or staleness",
        "Check transform publishers and recording coverage around the observed range.",
    ),
    "BAG-007": (
        "Recorded clock inconsistency",
        "Include /clock and check the simulated clock source for resets or jumps.",
    ),
    "BAG-008": (
        "Expected topic missing from the recording",
        "Check the recorder's topic selection and publisher availability.",
    ),
    "BAG-009": (
        "Unusual recorded message size",
        "Inspect the message shape, driver state and compression settings.",
    ),
    "BAG-010": (
        "Bag integrity warning",
        "Inspect recorder logs and retain a copy before recovering or reindexing the bag.",
    ),
}


def _finding(
    summary: BagSummary,
    rule_id: str,
    topic: str | None,
    first: int,
    last: int,
    explanation: str,
    data: dict[str, JsonValue],
    *,
    confidence: float = 1.0,
    identity: str = "",
    title: str | None = None,
) -> Finding:
    digest = sha256(
        f"{summary.bag.bag_id}|{rule_id}|{topic or ''}{identity}".encode()
    ).hexdigest()[:20]
    default_title, action = _VERSIONED_DETAILS[rule_id]
    return Finding(
        id=digest,
        rule_id=rule_id,
        category="bags",
        severity=(
            "error"
            if rule_id in {"BAG-006", "BAG-010"}
            else "info"
            if rule_id == "BAG-009"
            else "warning"
        ),
        title=title or default_title,
        summary=explanation,
        entities=[topic] if topic else [],
        evidence=[
            Evidence(
                id=f"{digest}-range",
                kind="bag_range",
                payload={"topic": topic, "start_ns": first, "end_ns": last, **data},
            )
        ],
        fixes=[
            Fix(
                id=f"{digest}-fix",
                title=action,
                kind="config",
                risk="low",
                confidence=confidence,
            )
        ],
        confidence=confidence,
        first_seen=_EPOCH + timedelta(microseconds=first // 1_000),
        last_seen=_EPOCH + timedelta(microseconds=last // 1_000),
        source_id=summary.bag.bag_id,
    )


def _index_findings(db: DuckDBPyConnection, summary: BagSummary) -> Iterator[Finding]:
    gaps = db.execute("""
        SELECT name, count(*), min(start_ns), max(end_ns), max(end_ns - start_ns)
        FROM gaps JOIN topics ON id = topic_id GROUP BY name ORDER BY name
    """).fetchall()
    for topic, count, first, last, largest in gaps:
        yield _finding(
            summary,
            "BAG-001",
            topic,
            first,
            last,
            f"{topic} has {count} gaps above the estimated period threshold.",
            {"gap_count": count, "longest_gap_ns": largest},
            confidence=0.9,
        )

    rates = db.execute("""
        WITH windows AS (
            SELECT t.name, s.second, s.count,
                   lag(s.second, 3) OVER base AS left_second,
                   lead(s.second, 2) OVER base AS right_second,
                   median(s.count) OVER preceding AS before,
                   min(s.count) OVER preceding AS before_min,
                   max(s.count) OVER preceding AS before_max,
                   median(s.count) OVER following AS after,
                   min(s.count) OVER following AS after_min,
                   max(s.count) OVER following AS after_max
            FROM seconds s JOIN topics t ON t.id = s.topic_id
            JOIN topic_statistics ts ON ts.topic_id = s.topic_id
            WHERE s.second > ts.first_ns // 1000000000 AND s.second < ts.last_ns // 1000000000
            WINDOW base AS (PARTITION BY s.topic_id ORDER BY s.second),
                   preceding AS (base ROWS BETWEEN 3 PRECEDING AND 1 PRECEDING),
                   following AS (base ROWS BETWEEN CURRENT ROW AND 2 FOLLOWING)
        ), changes AS (
            SELECT name, second, before, after,
                   row_number() OVER (PARTITION BY name ORDER BY second) AS occurrence
            FROM windows
            WHERE second - left_second = 3 AND right_second - second = 2
              AND before_max <= before_min * 1.25 AND after_max <= after_min * 1.25
              AND greatest(before, after) >= 2 * least(before, after)
        ) SELECT name, second, before, after FROM changes WHERE occurrence = 1 ORDER BY name
    """).fetchall()
    for topic, second, before, after in rates:
        yield _finding(
            summary,
            "BAG-002",
            topic,
            (second - 3) * _SECOND,
            (second + 3) * _SECOND,
            f"{topic} changed from {before:g} Hz to {after:g} Hz across consecutive three-second windows.",
            {
                "transition_ns": second * _SECOND,
                "before_hz": float(before),
                "after_hz": float(after),
            },
            confidence=0.85,
        )

    order = db.execute("""
        WITH stamps AS (
            SELECT topic_id, timestamp_ns, nullif(header_ns, 0) AS header_stamp_ns,
                   lag(timestamp_ns) OVER stream AS previous_ns,
                   lag(nullif(header_ns, 0)) OVER stream AS previous_header_ns
            FROM messages
            WINDOW stream AS (PARTITION BY topic_id ORDER BY rowid)
        ), comparisons AS (
            SELECT *, least(timestamp_ns, previous_ns) AS pair_start,
                      greatest(timestamp_ns, previous_ns) AS pair_end,
                      header_stamp_ns <= previous_header_ns AS header_disorder
            FROM stamps
        ) SELECT name, msgtype, count(*) FILTER (WHERE timestamp_ns < previous_ns),
               count(*) FILTER (WHERE timestamp_ns = previous_ns),
               count(*) FILTER (WHERE header_stamp_ns < previous_header_ns),
               count(*) FILTER (WHERE header_stamp_ns = previous_header_ns),
               min(pair_start), max(pair_end),
               min(pair_start) FILTER (WHERE header_disorder),
               max(pair_end) FILTER (WHERE header_disorder)
        FROM comparisons JOIN topics ON id = topic_id
        WHERE timestamp_ns <= previous_ns OR header_disorder
        GROUP BY name, msgtype ORDER BY name, msgtype
    """).fetchall()
    time_ranges = {(topic, msgtype): values for topic, msgtype, *values in order}
    offsets = db.execute(
        """
        WITH offsets AS (
            SELECT topic_id, timestamp_ns, timestamp_ns::HUGEINT - header_ns AS offset_ns
            FROM messages JOIN topic_statistics USING (topic_id)
            WHERE header_count >= 3 AND header_ns IS NOT NULL
              AND greatest(abs(header_offset_min_ms), abs(header_offset_max_ms)) >= 1000
        ) SELECT name, msgtype, count(*) FILTER (WHERE offset_ns > 0),
               count(*) FILTER (WHERE offset_ns < 0), min(timestamp_ns), max(timestamp_ns),
               min(offset_ns), max(offset_ns)
        FROM offsets JOIN topics ON id = topic_id
        WHERE abs(offset_ns) >= ? GROUP BY name, msgtype ORDER BY name, msgtype
        """,
        [_SECOND],
    ).fetchall()
    offset_ranges = {
        (topic, msgtype): (behind, ahead, start, end, low, high)
        for topic, msgtype, behind, ahead, start, end, low, high in offsets
    }
    name_counts = Counter(topic.name for topic in summary.topics)
    for topic in summary.topics:
        if topic.first_ns is None or topic.last_ns is None:
            continue
        mean_offset = topic.header_offset_mean_ms
        offset = offset_ranges.get((topic.name, topic.type))
        large_offset = offset is not None and (
            offset[0] + offset[1] >= 3
            or (mean_offset is not None and abs(mean_offset) >= 1_000)
        )
        disorder = time_ranges.get((topic.name, topic.type))
        if disorder is None and not large_offset:
            continue
        (
            backwards,
            repeats,
            header_backwards,
            header_repeats,
            first,
            last,
            header_first,
            header_last,
        ) = disorder or (0, 0, 0, 0, None, None, None, None)
        evidence: dict[str, JsonValue] = {
            "mean_header_offset_ms": mean_offset,
            "reversed_timestamps": backwards,
            "repeated_timestamps": repeats,
            "reversed_header_timestamps": header_backwards,
            "repeated_header_timestamps": header_repeats,
        }
        description = []
        if backwards or repeats:
            description.append(
                f"{topic.name} has {backwards} reversed and {repeats} repeated adjacent log timestamps."
            )
        if header_backwards or header_repeats:
            evidence.update(
                header_order_start_ns=str(header_first),
                header_order_end_ns=str(header_last),
            )
            description.append(
                f"{topic.name} has {header_backwards} reversed and {header_repeats} repeated adjacent header stamps."
            )
        if large_offset and offset is not None:
            behind, ahead, start, end, low, high = offset
            first = start if first is None else min(first, start)
            last = end if last is None else max(last, end)
            evidence.update(
                header_behind_count=behind,
                header_ahead_count=ahead,
                header_offset_start_ns=str(start),
                header_offset_end_ns=str(end),
                min_anomalous_offset_ns=str(low),
                max_anomalous_offset_ns=str(high),
            )
            description.append(
                f"{topic.name} has {behind + ahead} header stamps differing from log time by at least one second. "
                f"{behind} are behind log time and {ahead} are ahead."
            )
        yield _finding(
            summary,
            "BAG-003",
            topic.name,
            first,
            last,
            " ".join(description),
            evidence,
            identity=f"|{topic.type}" if name_counts[topic.name] > 1 else "",
        )

    outliers = db.execute("""
        WITH sizes AS (
            SELECT topic_id, approx_quantile(size_bytes, 0.25) AS q1,
                   approx_quantile(size_bytes, 0.5) AS mid,
                   approx_quantile(size_bytes, 0.75) AS q3
            FROM messages GROUP BY topic_id HAVING count(*) >= 20
        ), limits AS (
            SELECT topic_id, mid, greatest(128, 4.0 * (q3 - q1), mid * 0.5) AS distance
            FROM sizes
        )
        SELECT name, msgtype, mid, distance, count(*), min(timestamp_ns), max(timestamp_ns),
               min(size_bytes), max(size_bytes)
        FROM messages JOIN limits USING (topic_id) JOIN topics ON id = topic_id
        WHERE abs(size_bytes - mid) > distance
        GROUP BY name, msgtype, mid, distance ORDER BY name, msgtype
    """).fetchall()
    for (
        topic,
        msgtype,
        median,
        distance,
        count,
        first,
        last,
        smallest,
        largest,
    ) in outliers:
        yield _finding(
            summary,
            "BAG-009",
            topic,
            first,
            last,
            f"{topic} has {count} messages with payload sizes outside its typical range.",
            {
                "message_type": msgtype,
                "outlier_count": count,
                "median_bytes": median,
                "distance_threshold_bytes": float(distance),
                "smallest_outlier_bytes": smallest,
                "largest_outlier_bytes": largest,
            },
            confidence=0.85,
            identity=f"|{msgtype}",
        )


def _has_floats(store: Typestore) -> bool:
    for _, fields_in_type in store.fielddefs.values():
        for _, item in fields_in_type:
            match item:
                case Nodetype.BASE, ("float32" | "float64" | "float128", _):
                    return True
                case Nodetype.ARRAY | Nodetype.SEQUENCE, (
                    (Nodetype.BASE, ("float32" | "float64" | "float128", _)),
                    _,
                ):
                    return True
    return False


def _nonfinite(value: object, key: str = "") -> tuple[str, str] | None:
    if isinstance(value, float):
        if not math.isfinite(value):
            return key, str(value)
    elif isinstance(value, np.ndarray):
        if value.dtype.kind == "f" and value.size:
            bad = ~np.isfinite(value)
            if bad.any():
                index = int(bad.argmax())
                return f"{key}[{index}]", str(value.flat[index])
    elif isinstance(value, list | tuple):
        for index, item in enumerate(value):
            if found := _nonfinite(item, f"{key}[{index}]"):
                return found
    elif not isinstance(value, type) and is_dataclass(value):
        for field in fields(value):
            if found := _nonfinite(
                getattr(value, field.name), f"{key}.{field.name}".lstrip(".")
            ):
                return found
    return None


def _payload_findings(
    source: BagSource,
    summary: BagSummary,
    ros_distro: str | None,
    workspace: Path | None,
    expected_variation: tuple[NumericField, ...],
) -> Iterator[Finding]:
    stores: dict[tuple[str, str, str, str], Typestore | None] = {}
    no_floats: set[tuple[str, str, str, str]] = set()
    observed: set[str] = set()
    malformed: set[str] = set()
    signals = SignalChecks()
    expected_topics = {field.topic for field in expected_variation}
    topic_types = Counter(
        item.name for item in summary.topics if item.name in expected_topics
    )
    flatlines = FlatlineChecks(
        expected_variation,
        {
            item.name: max(_SECOND, int(5 * _SECOND / item.rate_hz))
            for item in summary.topics
            if topic_types[item.name] == 1
            and len(item.schemas) <= 1
            and item.rate_hz is not None
            and item.rate_hz > 0
        },
    )
    signal_conditions: set[tuple[str, str, str]] = set()

    def signal_finding(anomaly: SignalAnomaly) -> Iterator[Finding]:
        condition = str(anomaly.data["condition"])
        key = (anomaly.rule_id, anomaly.topic, condition)
        if key not in signal_conditions:
            signal_conditions.add(key)
            yield _finding(
                summary,
                anomaly.rule_id,
                anomaly.topic,
                anomaly.first,
                anomaly.last,
                anomaly.explanation,
                anomaly.data,
                identity=f"|{condition}",
            )

    for record in read_records(source):
        if not isinstance(record, BagMessage):
            continue
        channel: BagChannel = record.channel
        topic = channel.topic
        check_signal = signals.supports(record)
        check_flatline = flatlines.supports(topic)
        if topic in observed and not check_signal and not check_flatline:
            continue
        key = (
            channel.msgtype,
            channel.encoding,
            channel.schema_encoding,
            channel.schema,
        )
        if key in no_floats and not check_signal and not check_flatline:
            continue
        if key not in stores:
            try:
                store = decoder(channel, ros_distro, workspace)
            except BagError:
                stores[key] = None
            else:
                if not _has_floats(store):
                    no_floats.add(key)
                    if not check_signal and not check_flatline:
                        continue
                stores[key] = store
        store = stores[key]
        if store is None:
            flatlines.interrupt(topic)
            continue
        try:
            message = store.deserialize_cdr(record.data, channel.msgtype)
        except (
            SerdeError,
            TypesysError,
            struct.error,
            AssertionError,
            ValueError,
            IndexError,
        ) as exc:
            flatlines.interrupt(topic)
            if topic not in malformed:
                malformed.add(topic)
                yield _finding(
                    summary,
                    "BAG-010",
                    topic,
                    record.log_ns,
                    record.log_ns,
                    f"A recorded {topic} message could not be decoded using {channel.msgtype}.",
                    {"message_type": channel.msgtype, "decode_error": str(exc)},
                )
            continue
        if check_flatline:
            flatlines.observe(topic, record.log_ns, message)
        if topic not in observed and (found := _nonfinite(message)):
            field, value = found
            observed.add(topic)
            yield _finding(
                summary,
                "BAG-004",
                topic,
                record.log_ns,
                record.log_ns,
                f"{topic} contained {value} at {field}.",
                {"first_nonfinite_field": field, "value": value},
            )
        if check_signal:
            try:
                for anomaly in signals.observe(record, message):
                    yield from signal_finding(anomaly)
            except (AttributeError, IndexError, OverflowError, TypeError, ValueError):
                # An embedded schema with a familiar name can have a different shape.
                # It still participates in generic timestamp and size checks.
                continue

    for anomaly in signals.finish(summary.bag.end_ns):
        yield from signal_finding(anomaly)
    for field, segment in flatlines.matches():
        yield _finding(
            summary,
            "BAG-004",
            field.topic,
            segment.first_ns,
            segment.last_ns,
            f"The field {field.selector} stayed at {segment.value} for {segment.samples} consecutive recorded samples.",
            {
                "condition": "constant_expected_variation",
                "field": field.selector,
                "value": str(segment.value),
                "sample_count": segment.samples,
                "duration_ns": segment.duration_ns,
                "min_samples": MIN_SAMPLES,
                "min_duration_ns": MIN_DURATION_NS,
            },
            identity=f"|constant_expected_variation|{field.selector}",
            title="Expected signal stayed constant",
        )


def diagnose(
    db: DuckDBPyConnection,
    source: BagSource,
    summary: BagSummary,
    workspace: Path | None,
    *,
    expected_topics: Collection[str] = (),
    expected_variation: tuple[NumericField, ...] = (),
    use_sim_time: bool = False,
) -> list[Finding]:
    findings = list(_index_findings(db, summary))
    findings.extend(
        _payload_findings(
            source, summary, summary.ros_distro, workspace, expected_variation
        )
    )
    if expected_topics or use_sim_time:
        observed = {item.name for item in summary.topics if item.count}
        missing = sorted(set(expected_topics) - observed)
        for topic in missing:
            findings.append(
                _finding(
                    summary,
                    "BAG-008",
                    topic,
                    summary.bag.start_ns,
                    summary.bag.end_ns,
                    f"No messages for the expected topic {topic} were recorded.",
                    {"condition": "missing_expected_topic", "expected_topic": topic},
                )
            )
        if use_sim_time and not any(
            item.name == "/clock" and item.type == CLOCK_TYPE and item.count
            for item in summary.topics
        ):
            findings.append(
                _finding(
                    summary,
                    "BAG-007",
                    "/clock",
                    summary.bag.start_ns,
                    summary.bag.end_ns,
                    "Simulated time was declared, but the recording has no /clock messages.",
                    {"condition": "missing_sim_clock", "use_sim_time": True},
                    identity="|missing_sim_clock",
                )
            )
    if summary.issues:
        findings.append(
            _finding(
                summary,
                "BAG-010",
                None,
                summary.bag.start_ns,
                summary.bag.end_ns,
                "The bag was readable with recorded metadata or index issues.",
                {"issues": list(summary.issues)},
            )
        )
    return sorted(
        findings, key=lambda item: (item.first_seen, item.rule_id, item.entities)
    )
