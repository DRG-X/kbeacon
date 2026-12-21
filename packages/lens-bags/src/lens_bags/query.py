"""Compute scalar bag observations with exact nanosecond evidence."""

import re
import sqlite3
from contextlib import closing, nullcontext

from duckdb import DuckDBPyConnection
from lens_core.bag_query import Aggregation as Aggregation
from lens_core.models import Contract

from lens_bags.comparison import _Statistics
from lens_bags.fields import numeric_fields, read_numeric_rows
from lens_bags.index import IndexedBag, _connect
from lens_bags.reader import BagError

_TOPIC_NAME = re.compile(r"/[A-Za-z_][A-Za-z0-9_]*(?:/[A-Za-z_][A-Za-z0-9_]*)*")
_FIELD_OPERATIONS = frozenset({"min", "max", "mean", "std", "p50", "p95", "p99"})
_PERCENTILES = {"p50": 50, "p95": 95, "p99": 99}
_SECOND = 1_000_000_000


class BagQuery(Contract):
    aggregation: Aggregation
    topic: str
    field: str | None = None
    start_ns: int | None = None
    end_ns: int | None = None


class BagQueryResult(Contract):
    id: str = "bag_query_1"
    bag_id: str
    query: BagQuery
    value: int | float | None
    sample_count: int
    query_start_ns: int
    query_end_ns: int
    start_ns: int
    end_ns: int
    issue: str | None = None


def _topic_result(
    db: DuckDBPyConnection, bag: IndexedBag, query: BagQuery, start: int, end: int
) -> BagQueryResult:
    if query.aggregation == "gaps":
        row = db.execute(
            """SELECT count(*), min(start_ns), max(end_ns)
               FROM gaps JOIN topics ON topics.id = gaps.topic_id
               WHERE name = ? AND start_ns >= ? AND end_ns < ?""",
            (query.topic, start, end),
        ).fetchone()
    else:
        row = db.execute(
            """SELECT count(*), min(timestamp_ns), max(timestamp_ns)
               FROM messages JOIN topics ON topics.id = messages.topic_id
               WHERE name = ? AND timestamp_ns >= ? AND timestamp_ns < ?""",
            (query.topic, start, end),
        ).fetchone()
    assert row is not None
    count, first, last = row
    value: int | float | None = count
    issue = None
    if query.aggregation == "first":
        value, last = first, first
    elif query.aggregation == "last":
        value, first = last, last
    elif query.aggregation == "rate":
        value = (
            (count - 1) * _SECOND / (last - first)
            if first is not None and last > first
            else None
        )
        if value is None:
            issue = "Rate needs at least two distinct observed timestamps"
    if value is None and issue is None:
        issue = "No messages were recorded in the selected interval"
    return BagQueryResult(
        bag_id=bag.bag_id,
        query=query,
        value=value,
        sample_count=count,
        query_start_ns=start,
        query_end_ns=end,
        start_ns=start if first is None else first,
        end_ns=end if last is None else last,
        issue=issue,
    )


def _percentile(db: sqlite3.Connection, count: int, percentage: int) -> float:
    offset, remainder = divmod((count - 1) * percentage, 100)
    values = db.execute(
        "SELECT value FROM projection ORDER BY value LIMIT ? OFFSET ?",
        (2 if remainder else 1, offset),
    ).fetchall()
    low = values[0][0]
    if not remainder:
        return low
    fraction = remainder / 100
    return low * (1 - fraction) + values[1][0] * fraction


def _field_result(
    bag: IndexedBag, query: BagQuery, start: int, end: int
) -> BagQueryResult:
    fields = numeric_fields((f"{query.topic}:{query.field}",))
    percentage = _PERCENTILES.get(query.aggregation)
    stats = _Statistics()
    first = last = minimum_at = maximum_at = None
    with closing(sqlite3.connect("")) if percentage else nullcontext() as projection:
        if projection is not None:
            projection.execute("PRAGMA temp_store = FILE")
            projection.execute("CREATE TABLE projection(value REAL NOT NULL)")
        for timestamp, _, (value,) in read_numeric_rows(
            bag.source, fields, start, end, bag.ros_distro, bag.workspace
        ):
            if value is None:
                continue
            first = timestamp if first is None else min(first, timestamp)
            last = timestamp if last is None else max(last, timestamp)
            if minimum_at is None or (value, timestamp) < (stats.minimum, minimum_at):
                minimum_at = timestamp
            if maximum_at is None or (value, -timestamp) > (stats.maximum, -maximum_at):
                maximum_at = timestamp
            stats.add(value)
            if projection is not None:
                projection.execute("INSERT INTO projection VALUES (?)", (value,))
        observed = stats.result(None)
        values = {
            "count": observed.count,
            "min": observed.minimum,
            "max": observed.maximum,
            "mean": observed.mean,
            "std": observed.stddev,
        }
        value = values.get(query.aggregation)
        if projection is not None and percentage and observed.count:
            value = _percentile(projection, observed.count, percentage)
    if query.aggregation == "min":
        first = last = minimum_at
    elif query.aggregation == "max":
        first = last = maximum_at
    return BagQueryResult(
        bag_id=bag.bag_id,
        query=query,
        value=value,
        sample_count=observed.count,
        query_start_ns=start,
        query_end_ns=end,
        start_ns=start if first is None else first,
        end_ns=end if last is None else last,
        issue=observed.issue if value is None else None,
    )


def bag_query(bag: IndexedBag, query: BagQuery) -> BagQueryResult:
    """Query one exact observed statistic in a half-open bag time range."""
    if _TOPIC_NAME.fullmatch(query.topic) is None:
        raise BagError("Select a recorded ROS topic by its absolute name")
    if query.field is None and query.aggregation in _FIELD_OPERATIONS:
        raise BagError("Select a numeric field using /topic:message.field")
    if query.field is not None and query.aggregation not in _FIELD_OPERATIONS | {
        "count"
    }:
        raise BagError("This measurement applies to a topic rather than its fields")
    bag._check_source()
    with _connect(bag.index_path, read_only=True) as db:
        start, end = bag._range(db, query.start_ns, query.end_ns)
        if not db.execute(
            "SELECT 1 FROM topics WHERE name = ?", (query.topic,)
        ).fetchone():
            raise BagError("The requested topic is absent from this recording")
        if query.field is None:
            return _topic_result(db, bag, query, start, end)
    return _field_result(bag, query, start, end)
