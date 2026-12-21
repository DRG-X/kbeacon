"""Bounded local storage for already validated explanation selections."""

import sqlite3
from contextlib import closing
from pathlib import Path

from lens_server.provider_budget import open_provider_database, provider_state_path

MAX_ENTRIES = 256


class ExplanationCache:
    def __init__(self, path: Path, *, namespace: str) -> None:
        self._path = path
        self.namespace = namespace

    @classmethod
    def for_user(cls, *, namespace: str):
        return cls(
            provider_state_path("provider-explanations.sqlite3"), namespace=namespace
        )

    def _database(self) -> sqlite3.Connection:
        db = open_provider_database(self._path)
        try:
            db.execute(
                "CREATE TABLE IF NOT EXISTS explanations("
                "fingerprint TEXT PRIMARY KEY, draft TEXT NOT NULL)"
            )
        except sqlite3.Error:
            db.close()
            raise
        return db

    def lookup(self, fingerprint: str) -> str | None:
        try:
            with closing(self._database()) as db:
                row = db.execute(
                    "SELECT draft FROM explanations WHERE fingerprint = ?",
                    (fingerprint,),
                ).fetchone()
            return row[0] if row else None
        except (OSError, ValueError, sqlite3.Error):
            return None

    def store(self, fingerprint: str, draft: str) -> None:
        try:
            with closing(self._database()) as db, db:
                db.execute(
                    "INSERT OR REPLACE INTO explanations VALUES (?, ?)",
                    (fingerprint, draft),
                )
                db.execute(
                    "DELETE FROM explanations WHERE rowid IN ("
                    "SELECT rowid FROM explanations ORDER BY rowid DESC LIMIT -1 OFFSET ?)",
                    (MAX_ENTRIES,),
                )
        except (OSError, ValueError, sqlite3.Error):
            pass
