"""Local snapshot and finding persistence with source-scoped live hysteresis."""

import sqlite3
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import RLock

from lens_core.models import Finding, LogEntry, Snapshot
from lens_core.rules import Rule, evaluate_snapshot
from lens_core.rules.rate_baseline import RateBaseline

from lens_server.knowledge import log_signatures
from lens_server.suppressions import FindingSuppression, apply_suppressions


def _time(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="microseconds")


class SnapshotStore:
    def __init__(
        self,
        path: Path | None = None,
        *,
        retention: timedelta = timedelta(minutes=15),
        extra_rules: tuple[Rule, ...] = (),
        suppressions: tuple[FindingSuppression, ...] = (),
        rate_baseline: RateBaseline | None = None,
    ) -> None:
        if retention <= timedelta():
            raise ValueError("Snapshot retention must be positive")
        self._lock = RLock()
        self._db = sqlite3.connect(
            str(path) if path else ":memory:", check_same_thread=False
        )
        self._db.row_factory = sqlite3.Row
        self._retention = retention
        self._extra_rules = extra_rules
        self._suppressions = suppressions
        self._rate_baseline = rate_baseline
        with self._db:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.executescript("""
                CREATE TABLE IF NOT EXISTS snapshots (
                    source TEXT NOT NULL, captured TEXT NOT NULL, body TEXT NOT NULL,
                    PRIMARY KEY (source, captured)
                );
                CREATE INDEX IF NOT EXISTS snapshots_capture ON snapshots(captured);
                CREATE TABLE IF NOT EXISTS finding_state (
                    source TEXT NOT NULL, id TEXT NOT NULL, body TEXT NOT NULL,
                    hits INTEGER NOT NULL, misses INTEGER NOT NULL,
                    PRIMARY KEY (source, id)
                );
                CREATE TABLE IF NOT EXISTS log_events (
                    source TEXT NOT NULL, captured TEXT NOT NULL, batch_index INTEGER NOT NULL,
                    stamp TEXT NOT NULL, node TEXT NOT NULL, level TEXT NOT NULL, body TEXT NOT NULL,
                    PRIMARY KEY (source, captured, batch_index)
                );
                CREATE INDEX IF NOT EXISTS log_events_stamp ON log_events(source, stamp);
            """)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def latest(
        self, source: str | None = None, *, at: datetime | None = None
    ) -> Snapshot | None:
        with self._lock:
            row = self._db.execute(
                """SELECT body FROM snapshots
                   WHERE (? IS NULL OR source = ?) AND (? IS NULL OR captured <= ?)
                   ORDER BY captured DESC, source ASC LIMIT 1""",
                (source, source, _time(at) if at else None, _time(at) if at else None),
            ).fetchone()
        return Snapshot.model_validate_json(row["body"]) if row else None

    def sources(self) -> list[str]:
        with self._lock:
            return [
                row[0]
                for row in self._db.execute(
                    "SELECT DISTINCT source FROM snapshots ORDER BY source"
                )
            ]

    def findings(self, source: str, *, include_resolved: bool = False) -> list[Finding]:
        with self._lock:
            rows = self._db.execute(
                "SELECT body FROM finding_state WHERE source = ? AND hits >= 3 ORDER BY id",
                (source,),
            ).fetchall()
        found = apply_suppressions(
            (Finding.model_validate_json(row[0]) for row in rows), self._suppressions
        )
        return [
            item for item in found if include_resolved or item.status in {"open", "ack"}
        ]

    def acknowledge(
        self, source: str, finding_id: str, *, acknowledged: bool
    ) -> Finding | None:
        with self._lock, self._db:
            row = self._db.execute(
                "SELECT body FROM finding_state WHERE source = ? AND id = ? AND hits >= 3",
                (source, finding_id),
            ).fetchone()
            if row is None:
                return None
            finding = Finding.model_validate_json(row["body"])
            visible = apply_suppressions((finding,), self._suppressions)[0]
            if visible.status not in {"open", "ack"}:
                return None
            status = "ack" if acknowledged else "open"
            if finding.status == status:
                return finding
            updated = finding.model_copy(update={"status": status})
            self._db.execute(
                "UPDATE finding_state SET body = ? WHERE source = ? AND id = ?",
                (updated.model_dump_json(), source, finding_id),
            )
            return updated

    def logs(
        self,
        source: str,
        *,
        since: datetime | None = None,
        until: datetime | None = None,
        node: str | None = None,
        level: str | None = None,
    ) -> list[LogEntry]:
        stamp_from = _time(since) if since else None
        stamp_to = _time(until) if until else None
        with self._lock:
            rows = self._db.execute(
                """SELECT body FROM log_events
                   WHERE source = ? AND (? IS NULL OR stamp >= ?) AND (? IS NULL OR stamp <= ?)
                     AND (? IS NULL OR node = ?) AND (? IS NULL OR level = ?)
                   ORDER BY stamp DESC, captured DESC, batch_index DESC LIMIT 5000""",
                (
                    source,
                    stamp_from,
                    stamp_from,
                    stamp_to,
                    stamp_to,
                    node,
                    node,
                    level,
                    level,
                ),
            ).fetchall()
        return [LogEntry.model_validate_json(row[0]) for row in reversed(rows)]

    def diagnose(
        self, snapshot: Snapshot, *, rule_id: str | None = None
    ) -> list[Finding]:
        return apply_suppressions(
            self._evaluate(snapshot, rule_id=rule_id), self._suppressions
        )

    def _evaluate(
        self, snapshot: Snapshot, *, rule_id: str | None = None
    ) -> list[Finding]:
        recent = self.logs(
            snapshot.source_id,
            since=snapshot.ts - timedelta(seconds=10),
            until=snapshot.ts,
        )
        observed = snapshot.model_copy(update={"logs": recent})
        return evaluate_snapshot(
            observed,
            settings=self._rate_baseline.settings(observed)
            if self._rate_baseline
            else None,
            log_signatures=log_signatures(),
            extra_rules=self._extra_rules,
            rule_id=rule_id,
        )

    def record(self, snapshot: Snapshot) -> bool:
        captured = _time(snapshot.ts)
        source = snapshot.source_id
        with self._lock, self._db:
            previous = self._db.execute(
                "SELECT max(captured) FROM snapshots WHERE source = ?", (source,)
            ).fetchone()[0]
            if previous and captured <= previous:
                return False
            cutoff = _time(snapshot.ts - self._retention)
            self._db.execute(
                "INSERT INTO snapshots VALUES (?, ?, ?)",
                (source, captured, snapshot.model_dump_json()),
            )
            self._db.execute(
                "DELETE FROM snapshots WHERE source = ? AND captured < ?",
                (source, cutoff),
            )
            self._db.executemany(
                "INSERT INTO log_events VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    (
                        source,
                        captured,
                        index,
                        _time(entry.ts),
                        entry.node,
                        entry.level,
                        entry.model_dump_json(),
                    )
                    for index, entry in enumerate(snapshot.logs)
                ),
            )
            self._db.execute(
                "DELETE FROM log_events WHERE source = ? AND captured < ?",
                (source, cutoff),
            )
            self._update_findings(snapshot, self._evaluate(snapshot))
        return True

    def _update_findings(self, snapshot: Snapshot, findings: Iterable[Finding]) -> None:
        source = snapshot.source_id
        current = {item.id: item for item in findings}
        existing = self._db.execute(
            "SELECT * FROM finding_state WHERE source = ?", (source,)
        ).fetchall()
        for row in existing:
            previous = Finding.model_validate_json(row["body"])
            candidate = current.pop(previous.id, None)
            hits, misses = row["hits"], row["misses"]
            if candidate is not None:
                if previous.status == "resolved":
                    hits, misses = 1, 0
                    current[candidate.id] = candidate
                    continue
                hits, misses = min(3, hits + 1), 0
                finding = candidate.model_copy(
                    update={
                        "first_seen": previous.first_seen,
                        "occurrences": previous.occurrences + 1,
                        "status": "ack"
                        if previous.status == "ack"
                        else candidate.status,
                    }
                )
            elif hits < 3:
                self._db.execute(
                    "DELETE FROM finding_state WHERE source = ? AND id = ?",
                    (source, previous.id),
                )
                continue
            elif misses < 5:
                misses += 1
                finding = (
                    previous.model_copy(update={"status": "resolved"})
                    if misses == 5
                    else previous
                )
            else:
                continue
            self._db.execute(
                "UPDATE finding_state SET body = ?, hits = ?, misses = ? WHERE source = ? AND id = ?",
                (finding.model_dump_json(), hits, misses, source, finding.id),
            )
        for item in current.values():
            self._db.execute(
                "INSERT OR REPLACE INTO finding_state VALUES (?, ?, ?, 1, 0)",
                (source, item.id, item.model_dump_json()),
            )
