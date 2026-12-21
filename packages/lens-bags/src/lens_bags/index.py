"""Cancellable, on-disk index for read-only ROS 2 bags."""

from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from hashlib import sha256
from os import fstat
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal

import duckdb
import numpy as np
from lens_core.models import BagIndex, BagTopic, Contract, Finding, QoS
from numpy.typing import NDArray

from lens_bags.detectors import diagnose
from lens_bags.fields import SeriesPoint, numeric_fields, read_series
from lens_bags.messages import HeaderReader
from lens_bags.reader import (
    BagChannel,
    BagError,
    BagIssue,
    BagSource,
    open_source,
    read_records,
)
from lens_bags.report import ReportFormat, render_report
from lens_bags.rosout import RosoutReader

_SECOND = 1_000_000_000
_MEGABYTE = 1024 * 1024
_ROWS_PER_BATCH = 8192
_LOG_ERRORS_PER_BATCH = 1024
_MISSING_HEADER = -(2**63)
_CACHE_VERSION = b"roslens-bag-index-v3\x00"
_SQL_OPTIONS: dict[str, str | bool | int | float | list[str]] = {
    "threads": "1",
    "memory_limit": "256MB",
    "autoinstall_known_extensions": "false",
    "autoload_known_extensions": "false",
    "enable_external_access": "false",
}


class IndexCancelled(BagError):
    """The caller cancelled indexing before publication."""


@dataclass(frozen=True, slots=True)
class IndexProgress:
    messages: int
    stage: Literal["reading", "finalizing", "complete"]


class TopicSchema(Contract):
    encoding: str
    definition: str


class TopicSummary(BagTopic):
    first_ns: int | None
    last_ns: int | None
    payload_bytes: int
    rate_hz: float | None
    gap_count: int
    header_count: int
    header_offset_mean_ms: float | None
    header_offset_min_ms: float | None
    header_offset_max_ms: float | None
    schemas: list[TopicSchema]


class BagSummary(Contract):
    bag: BagIndex
    storage: Literal["mcap", "sqlite3"]
    ros_distro: str | None
    topics: list[TopicSummary]
    issues: list[str]


class DensityBin(Contract):
    start_ns: int
    end_ns: int
    count: int


class BagGap(Contract):
    start_ns: int
    end_ns: int


@dataclass(frozen=True, slots=True)
class BagLogError:
    timestamp_ns: int
    level: Literal["error", "fatal"]
    logger: str
    message: str


@dataclass(slots=True)
class _TopicMetadata:
    id: int
    qos: dict[str, None] = field(default_factory=dict)
    schemas: dict[tuple[str, str], None] = field(default_factory=dict)

    def update(self, channel: BagChannel) -> None:
        for profile in channel.qos:
            self.qos[profile.model_dump_json()] = None
        if channel.schema:
            self.schemas[(channel.schema_encoding, channel.schema)] = None


def _fingerprint(source: BagSource, distro: str | None) -> tuple[str, int]:
    digest = sha256(_CACHE_VERSION)
    digest.update((distro or "").encode())
    size_bytes = 0
    paths = (
        (*source.files, source.metadata)
        if source.metadata is not None
        else source.files
    )
    for path in paths:
        with path.open("rb") as stream:
            stat = fstat(stream.fileno())
            if source.path.is_dir():
                digest.update(str(path.relative_to(source.path)).encode())
            digest.update(f"\x00{stat.st_size}:{stat.st_mtime_ns}\x00".encode())
            digest.update(stream.read(_MEGABYTE))
            if stat.st_size > _MEGABYTE:
                stream.seek(max(_MEGABYTE, stat.st_size - _MEGABYTE))
                digest.update(stream.read(_MEGABYTE))
            if path != source.metadata:
                size_bytes += stat.st_size
    return digest.hexdigest(), size_bytes


def _connect(path: Path, *, read_only: bool = False) -> duckdb.DuckDBPyConnection:
    return duckdb.connect(str(path), read_only=read_only, config=_SQL_OPTIONS)


def _write_batch(
    db: duckdb.DuckDBPyConnection, columns: NDArray[np.int64], size: int
) -> None:
    db.register(
        "incoming_messages",
        {
            "topic_id": columns[0, :size],
            "timestamp_ns": columns[1, :size],
            "size_bytes": columns[2, :size],
            "header_ns": columns[3, :size],
        },
    )
    try:
        db.execute(
            """INSERT INTO messages
            SELECT topic_id, timestamp_ns, size_bytes, nullif(header_ns, ?)
            FROM incoming_messages
            """,
            [_MISSING_HEADER],
        )
    finally:
        db.unregister("incoming_messages")


def _build_index(
    source: BagSource,
    index: Path,
    *,
    ros_distro: str | None,
    check_cancelled: Callable[[], None],
    on_progress: Callable[[IndexProgress], None],
) -> int:
    headers = HeaderReader(ros_distro)
    rosout = RosoutReader(ros_distro, None)
    metadata: dict[tuple[str, str], _TopicMetadata] = {}
    topic_details: _TopicMetadata | None = None
    last_channel: BagChannel | None = None
    issues: dict[str, None] = {}
    columns = np.empty((4, _ROWS_PER_BATCH), dtype=np.int64)
    log_errors: list[BagLogError] = []
    processed = 0
    with _connect(index) as db:
        db.execute("""
            CREATE TABLE messages (topic_id INTEGER, timestamp_ns BIGINT, size_bytes INTEGER,
                header_ns BIGINT);
            CREATE TABLE topics (id INTEGER, name VARCHAR, msgtype VARCHAR);
            CREATE TABLE qos (topic_id INTEGER, profile VARCHAR);
            CREATE TABLE schemas (topic_id INTEGER, encoding VARCHAR, definition VARCHAR);
            CREATE TABLE issues (detail VARCHAR);
            CREATE TABLE log_errors (timestamp_ns BIGINT, level VARCHAR, logger VARCHAR,
                message VARCHAR);
        """)
        on_progress(IndexProgress(processed, "reading"))
        for record in read_records(source):
            if isinstance(record, BagIssue):
                issues[record.detail] = None
                continue
            if isinstance(record, BagChannel):
                key = (record.topic, record.msgtype)
                if key not in metadata:
                    metadata[key] = _TopicMetadata(len(metadata) + 1)
                metadata[key].update(record)
                continue
            if record.channel is not last_channel:
                last_channel = record.channel
                topic_details = metadata[(last_channel.topic, last_channel.msgtype)]
            assert topic_details is not None
            if not 0 <= record.log_ns < 2**63 - 1:
                raise BagError("Log timestamp outside the supported nanosecond range")
            header = headers.timestamp(record.channel, record.data)
            columns[:, processed % _ROWS_PER_BATCH] = (
                topic_details.id,
                record.log_ns,
                len(record.data),
                header if header is not None else _MISSING_HEADER,
            )
            if RosoutReader.supports(record.channel):
                entry = rosout.read(record)
                if entry is not None and entry.level in ("error", "fatal"):
                    log_errors.append(
                        BagLogError(
                            timestamp_ns=record.log_ns,
                            level=entry.level,
                            logger=entry.logger[:256],
                            message=entry.message,
                        )
                    )
                    if len(log_errors) == _LOG_ERRORS_PER_BATCH:
                        _write_log_errors(db, log_errors)
                        log_errors.clear()
            processed += 1
            if processed % _ROWS_PER_BATCH == 0:
                check_cancelled()
                _write_batch(db, columns, _ROWS_PER_BATCH)
                on_progress(IndexProgress(processed, "reading"))
        check_cancelled()
        if remainder := processed % _ROWS_PER_BATCH:
            _write_batch(db, columns, remainder)
        if log_errors:
            _write_log_errors(db, log_errors)
        on_progress(IndexProgress(processed, "finalizing"))
        for (name, msgtype), details in metadata.items():
            db.execute(
                "INSERT INTO topics VALUES (?, ?, ?)", (details.id, name, msgtype)
            )
            if details.qos:
                db.executemany(
                    "INSERT INTO qos VALUES (?, ?)",
                    [(details.id, profile) for profile in details.qos],
                )
            if details.schemas:
                db.executemany(
                    "INSERT INTO schemas VALUES (?, ?, ?)",
                    [(details.id, kind, schema) for kind, schema in details.schemas],
                )
        if issues:
            db.executemany(
                "INSERT INTO issues VALUES (?)", [(detail,) for detail in issues]
            )
        check_cancelled()
        db.execute("""
            CREATE TABLE topic_statistics AS
            SELECT topic_id, count(*) AS count, min(timestamp_ns) AS first_ns,
                   max(timestamp_ns) AS last_ns, sum(size_bytes) AS payload_bytes,
                   count(header_ns) AS header_count,
                   avg(timestamp_ns::HUGEINT - header_ns) / 1000000 AS header_offset_mean_ms,
                   min(timestamp_ns::HUGEINT - header_ns) / 1000000 AS header_offset_min_ms,
                   max(timestamp_ns::HUGEINT - header_ns) / 1000000 AS header_offset_max_ms
            FROM messages GROUP BY topic_id;
            CREATE TABLE seconds AS
            SELECT topic_id, timestamp_ns // 1000000000 AS second, count(*) AS count
            FROM messages GROUP BY topic_id, second;
        """)
        check_cancelled()
        db.execute("""
            CREATE TABLE gaps AS
            WITH intervals AS MATERIALIZED (
                SELECT topic_id, timestamp_ns AS end_ns,
                       lag(timestamp_ns) OVER (PARTITION BY topic_id ORDER BY timestamp_ns) AS start_ns
                FROM messages
            ), periods AS (
                SELECT topic_id, approx_quantile(end_ns - start_ns, 0.5) AS period_ns
                FROM intervals WHERE end_ns > start_ns GROUP BY topic_id
            )
            SELECT intervals.topic_id, start_ns, end_ns
            FROM intervals JOIN periods USING (topic_id)
            WHERE end_ns - start_ns > greatest(1000000000, 5.0 * period_ns);
        """)
        check_cancelled()
        db.execute("CHECKPOINT")
    return processed


def _write_log_errors(db: duckdb.DuckDBPyConnection, rows: list[BagLogError]) -> None:
    db.execute(
        "INSERT INTO log_errors SELECT unnest(?), unnest(?), unnest(?), unnest(?)",
        [
            [row.timestamp_ns for row in rows],
            [row.level for row in rows],
            [row.logger for row in rows],
            [row.message for row in rows],
        ],
    )


def _positive_limit(value: int, maximum: int, argument: str) -> None:
    if not 1 <= value <= maximum:
        raise ValueError(f"{argument} must be between 1 and {maximum}")


@dataclass(frozen=True, slots=True)
class IndexedBag:
    """Read-only queries against a generated cache and the original local bag."""

    source: BagSource
    index_path: Path
    bag_id: str
    size_bytes: int
    ros_distro: str | None
    workspace: Path | None

    def summary(self) -> BagSummary:
        with _connect(self.index_path, read_only=True) as db:
            qos: dict[int, list[QoS]] = {}
            for topic_id, profile in db.execute("SELECT * FROM qos").fetchall():
                qos.setdefault(topic_id, []).append(QoS.model_validate_json(profile))
            schemas: dict[int, list[TopicSchema]] = {}
            for topic_id, encoding, definition in db.execute(
                "SELECT * FROM schemas"
            ).fetchall():
                schemas.setdefault(topic_id, []).append(
                    TopicSchema(encoding=encoding, definition=definition)
                )
            columns = db.execute("""
                SELECT id, name, msgtype, coalesce(s.count, 0), first_ns, last_ns,
                       coalesce(payload_bytes, 0), coalesce(gap_count, 0),
                       coalesce(header_count, 0), header_offset_mean_ms, header_offset_min_ms,
                       header_offset_max_ms
                FROM topics
                LEFT JOIN topic_statistics s ON id = s.topic_id
                LEFT JOIN (SELECT topic_id, count(*) AS gap_count FROM gaps GROUP BY topic_id) g
                    ON id = g.topic_id
                ORDER BY name, msgtype
            """).fetchall()
            topics = []
            bag_topics = []
            for row in columns:
                (
                    topic_id,
                    name,
                    msgtype,
                    count,
                    first,
                    last,
                    payload,
                    gaps,
                    headers,
                    mean,
                    low,
                    high,
                ) = row
                base = BagTopic(
                    name=name,
                    type=msgtype,
                    count=count,
                    recorded_qos=qos.get(topic_id, []),
                )
                bag_topics.append(base)
                rate = (
                    (count - 1) * _SECOND / (last - first)
                    if first is not None and last > first
                    else None
                )
                topics.append(
                    TopicSummary(
                        **base.model_dump(),
                        first_ns=first,
                        last_ns=last,
                        payload_bytes=payload,
                        rate_hz=rate,
                        gap_count=gaps,
                        header_count=headers,
                        header_offset_mean_ms=mean,
                        header_offset_min_ms=low,
                        header_offset_max_ms=high,
                        schemas=schemas.get(topic_id, []),
                    )
                )
            first, last = self._bounds(db)
            issues = [
                row[0]
                for row in db.execute(
                    "SELECT detail FROM issues ORDER BY detail"
                ).fetchall()
            ]
        return BagSummary(
            bag=BagIndex(
                bag_id=self.bag_id,
                path=str(self.source.path),
                size_bytes=self.size_bytes,
                start_ns=first,
                end_ns=last,
                duration_s=(last - first) / _SECOND,
                topics=bag_topics,
            ),
            storage=self.source.storage,
            ros_distro=self.ros_distro,
            topics=topics,
            issues=issues,
        )

    @staticmethod
    def _bounds(db: duckdb.DuckDBPyConnection) -> tuple[int, int]:
        row = db.execute(
            "SELECT coalesce(min(first_ns), 0), coalesce(max(last_ns), 0) FROM topic_statistics"
        ).fetchone()
        assert row is not None
        return int(row[0]), int(row[1])

    def _range(
        self, db: duckdb.DuckDBPyConnection, start_ns: int | None, end_ns: int | None
    ) -> tuple[int, int]:
        first, last = self._bounds(db)
        start = first if start_ns is None else start_ns
        end = last + 1 if end_ns is None else end_ns
        if not 0 <= start < end < 2**63:
            raise ValueError(
                "Expected 0 <= start_ns < end_ns below the signed 64-bit limit"
            )
        return start, end

    def timeline(
        self,
        topic: str,
        *,
        start_ns: int | None = None,
        end_ns: int | None = None,
        max_bins: int = 600,
    ) -> list[DensityBin]:
        """Count messages per bin, including empty bins, in a half-open range."""
        _positive_limit(max_bins, 10_000, "max_bins")
        with _connect(self.index_path, read_only=True) as db:
            start, end = self._range(db, start_ns, end_ns)
            width = (end - start + max_bins - 1) // max_bins
            if start % _SECOND == end % _SECOND == width % _SECOND == 0:
                counts = db.execute(
                    """
                    SELECT (second - ?) // ? AS bucket, sum(s.count)
                    FROM seconds s JOIN topics ON topics.id = s.topic_id
                    WHERE name = ? AND second >= ? AND second < ? GROUP BY bucket
                """,
                    (
                        start // _SECOND,
                        width // _SECOND,
                        topic,
                        start // _SECOND,
                        end // _SECOND,
                    ),
                )
            else:
                counts = db.execute(
                    """
                    SELECT (timestamp_ns - ?) // ? AS bucket, count(*)
                    FROM messages JOIN topics ON topics.id = messages.topic_id
                    WHERE name = ? AND timestamp_ns >= ? AND timestamp_ns < ? GROUP BY bucket
                """,
                    (start, width, topic, start, end),
                )
            by_bucket = dict(counts.fetchall())
        return [
            DensityBin(
                start_ns=left,
                end_ns=min(left + width, end),
                count=by_bucket.get(index, 0),
            )
            for index, left in enumerate(range(start, end, width))
        ]

    def gaps(self, topic: str, *, limit: int = 1_000) -> list[BagGap]:
        _positive_limit(limit, 10_000, "limit")
        with _connect(self.index_path, read_only=True) as db:
            rows = db.execute(
                """
                SELECT start_ns, end_ns FROM gaps JOIN topics ON topics.id = gaps.topic_id
                WHERE name = ? ORDER BY start_ns, end_ns LIMIT ?
            """,
                (topic, limit),
            ).fetchall()
        return [BagGap(start_ns=start, end_ns=end) for start, end in rows]

    def log_errors(
        self,
        *,
        start_ns: int | None = None,
        end_ns: int | None = None,
        limit: int = 100,
    ) -> tuple[list[BagLogError], bool]:
        """Return indexed ROS errors in a half-open range and whether more match."""
        _positive_limit(limit, 100, "limit")
        with _connect(self.index_path, read_only=True) as db:
            query = "SELECT timestamp_ns, level, logger, message FROM log_errors"
            parameters = ()
            if start_ns is not None or end_ns is not None:
                query += " WHERE timestamp_ns >= ? AND timestamp_ns < ?"
                parameters = self._range(db, start_ns, end_ns)
            rows = db.execute(
                query + " ORDER BY timestamp_ns, rowid LIMIT ?",
                (*parameters, limit + 1),
            ).fetchall()
        return [BagLogError(*row) for row in rows[:limit]], len(rows) > limit

    def series(
        self,
        field: str,
        *,
        start_ns: int | None = None,
        end_ns: int | None = None,
        max_points: int = 2_000,
    ) -> list[SeriesPoint]:
        """Sample a numeric ROS field with min-max decimation."""
        if not 2 <= max_points <= 100_000:
            raise ValueError("max_points must be between 2 and 100000")
        self._check_source()
        with _connect(self.index_path, read_only=True) as db:
            start, end = self._range(db, start_ns, end_ns)
        return read_series(
            self.source, field, start, end, max_points, self.ros_distro, self.workspace
        )

    def _check_source(self) -> None:
        if _fingerprint(self.source, self.ros_distro)[0] != self.bag_id:
            raise BagError(
                "Bag changed after indexing. Index the updated bag before querying it."
            )

    def findings(
        self,
        *,
        expected_topics: Collection[str] = (),
        expected_variation: Collection[str] = (),
        use_sim_time: bool = False,
    ) -> list[Finding]:
        """Scan the indexed evidence and numeric message fields for deterministic findings."""
        if isinstance(expected_topics, str) or any(
            not isinstance(topic, str) or not topic.strip() for topic in expected_topics
        ):
            raise BagError("Provide a collection of nonempty expected topic names")
        if isinstance(expected_variation, str) or any(
            not isinstance(selector, str) for selector in expected_variation
        ):
            raise BagError("Provide numeric field selectors for expected variation")
        varied_fields = (
            numeric_fields(tuple(expected_variation)) if expected_variation else ()
        )
        self._check_source()
        summary = self.summary()
        with _connect(self.index_path, read_only=True) as db:
            return diagnose(
                db,
                self.source,
                summary,
                self.workspace,
                expected_topics=expected_topics,
                expected_variation=varied_fields,
                use_sim_time=use_sim_time,
            )

    def report(
        self,
        format: ReportFormat = "html",
        *,
        expected_topics: Collection[str] = (),
        expected_variation: Collection[str] = (),
        use_sim_time: bool = False,
    ) -> str:
        """Render a complete local incident report."""
        errors, more_errors = self.log_errors()
        return render_report(
            self.summary(),
            self.findings(
                expected_topics=expected_topics,
                expected_variation=expected_variation,
                use_sim_time=use_sim_time,
            ),
            format,
            log_errors=errors,
            more_log_errors=more_errors,
        )


def index_bag(
    path: str | Path,
    cache_root: str | Path,
    *,
    ros_distro: str | None = None,
    workspace: str | Path | None = None,
    on_progress: Callable[[IndexProgress], None] | None = None,
    is_cancelled: Callable[[], bool] | None = None,
) -> IndexedBag:
    """Build or reopen an on-disk index. Call from the server's background job runner."""

    def check_cancelled() -> None:
        if is_cancelled is not None and is_cancelled():
            raise IndexCancelled("Bag indexing cancelled")

    def progress(value: IndexProgress) -> None:
        if on_progress is not None:
            on_progress(value)

    check_cancelled()
    source = open_source(path)
    distro = ros_distro or source.ros_distro
    fingerprint, size_bytes = _fingerprint(source, distro)
    target = Path(cache_root).expanduser().resolve() / fingerprint
    target.mkdir(exist_ok=True, parents=True)
    index = target / "index.duckdb"
    if not index.is_file():
        with TemporaryDirectory(prefix="build-", dir=target) as scratch:
            temporary = Path(scratch) / "index.duckdb"
            count = _build_index(
                source,
                temporary,
                ros_distro=distro,
                check_cancelled=check_cancelled,
                on_progress=progress,
            )
            check_cancelled()
            if _fingerprint(source, distro)[0] != fingerprint:
                raise BagError(
                    "Bag changed during indexing. Close the recorder and retry."
                )
            temporary.replace(index)
            progress(IndexProgress(count, "complete"))
    return IndexedBag(
        source,
        index,
        fingerprint,
        size_bytes,
        distro,
        Path(workspace).resolve() if workspace else None,
    )
