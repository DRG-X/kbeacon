"""Serialize reviewed provider charges across local processes."""

import os
import sqlite3
import stat
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4


def provider_state_path(filename: str) -> Path:
    state_directory = Path(
        os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state"
    )
    return state_directory / "roslens" / filename


def open_provider_database(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory = path.parent.lstat()
    uid = os.getuid()
    if (
        not stat.S_ISDIR(directory.st_mode)
        or directory.st_mode & 0o077
        or directory.st_uid != uid
    ):
        raise ValueError("The local provider state directory must be private")
    fd = os.open(
        path,
        os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0),
        0o600,
    )
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_uid != uid:
            raise ValueError("The local provider state file must be private")
    finally:
        os.close(fd)
    return sqlite3.connect(path, timeout=2)


class ProviderBudgetExceeded(ValueError):
    """The configured daily allowance has no room for the proposed request."""


@dataclass(frozen=True)
class Reservation:
    id: str
    day: str
    amount_microusd: int


def _create_spend_table(db: sqlite3.Connection) -> None:
    db.execute(
        "CREATE TABLE IF NOT EXISTS spend(day TEXT PRIMARY KEY, micro_usd INTEGER NOT NULL)"
    )


class DailySpendLedger:
    def __init__(self, path: Path, limit_microusd: int):
        if not 0 <= limit_microusd <= 10**12:
            raise ValueError("Invalid daily provider allowance")
        self._path = path
        self._limit = limit_microusd

    @classmethod
    def for_user(cls, limit_microusd: int):
        return cls(provider_state_path("provider-budget.sqlite3"), limit_microusd)

    def daily_usage(self) -> tuple[int, int]:
        """Return today's settled charges plus outstanding reservations and the cap."""
        day = datetime.now(timezone.utc).date().isoformat()
        with closing(open_provider_database(self._path)) as db:
            _create_spend_table(db)
            row = db.execute(
                "SELECT micro_usd FROM spend WHERE day = ?", (day,)
            ).fetchone()
        return (row[0] if row else 0), self._limit

    def reserve(self, amount_microusd: int) -> Reservation:
        if not 0 <= amount_microusd <= self._limit:
            raise ProviderBudgetExceeded("The request exceeds the daily allowance")
        day = datetime.now(timezone.utc).date().isoformat()
        reservation = Reservation(uuid4().hex, day, amount_microusd)
        with closing(open_provider_database(self._path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            _create_spend_table(db)
            db.execute(
                "CREATE TABLE IF NOT EXISTS pending(id TEXT PRIMARY KEY, day TEXT NOT NULL, micro_usd INTEGER NOT NULL)"
            )
            db.execute("INSERT OR IGNORE INTO spend VALUES (?, 0)", (day,))
            result = db.execute(
                "UPDATE spend SET micro_usd = micro_usd + ? WHERE day = ? AND micro_usd <= ?",
                (amount_microusd, day, self._limit - amount_microusd),
            )
            if result.rowcount != 1:
                raise ProviderBudgetExceeded(
                    "The daily provider allowance has been reached"
                )
            db.execute(
                "INSERT INTO pending VALUES (?, ?, ?)",
                (reservation.id, day, amount_microusd),
            )
        return reservation

    def settle(self, reservation: Reservation, actual_microusd: int) -> None:
        if not 0 <= actual_microusd <= 10**12:
            raise ValueError("Invalid reported provider cost")
        with closing(open_provider_database(self._path)) as db, db:
            applied = db.execute(
                "DELETE FROM pending WHERE id = ? AND day = ? AND micro_usd = ?",
                (reservation.id, reservation.day, reservation.amount_microusd),
            )
            if applied.rowcount == 1:
                db.execute(
                    "UPDATE spend SET micro_usd = micro_usd + ? WHERE day = ?",
                    (actual_microusd - reservation.amount_microusd, reservation.day),
                )
