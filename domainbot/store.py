"""The watchlist, in one SQLite file."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .whois import Result

SCHEMA = """
CREATE TABLE IF NOT EXISTS watches (
    chat_id    INTEGER NOT NULL,
    domain     TEXT    NOT NULL,  -- bare label, without ".md"
    status     TEXT,              -- last definite status: 'free' or 'taken'; NULL until known
    state      TEXT,              -- registry state of a taken name, e.g. 'OK'
    expires    TEXT,
    checked_at TEXT,              -- UTC, last definite answer
    added_at   TEXT    NOT NULL,
    PRIMARY KEY (chat_id, domain)
);
CREATE TABLE IF NOT EXISTS alarms (
    chat_id    INTEGER NOT NULL,  -- a freed-up name we keep reminding this chat about
    domain     TEXT    NOT NULL,  -- until they tap "stop" or it gets taken
    started_at TEXT    NOT NULL,  -- UTC, when the alarm was armed
    PRIMARY KEY (chat_id, domain)
);
"""


@dataclass(frozen=True)
class Watch:
    chat_id: int
    domain: str
    status: str | None
    state: str | None
    expires: str | None
    checked_at: str | None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: Path | str) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path))
        self._db.row_factory = sqlite3.Row
        self._db.executescript(SCHEMA)
        self._db.commit()

    def close(self) -> None:
        self._db.close()

    def add(self, chat_id: int, domain: str) -> bool:
        """Start watching. False if this chat already watches the name."""
        with self._db:
            cur = self._db.execute(
                "INSERT OR IGNORE INTO watches (chat_id, domain, added_at) VALUES (?, ?, ?)",
                (chat_id, domain, _now()),
            )
        return cur.rowcount == 1

    def remove(self, chat_id: int, domain: str) -> bool:
        with self._db:
            cur = self._db.execute(
                "DELETE FROM watches WHERE chat_id = ? AND domain = ?", (chat_id, domain)
            )
        return cur.rowcount == 1

    def get(self, chat_id: int, domain: str) -> Watch | None:
        row = self._db.execute(
            "SELECT * FROM watches WHERE chat_id = ? AND domain = ?", (chat_id, domain)
        ).fetchone()
        return _watch(row) if row else None

    def for_chat(self, chat_id: int) -> list[Watch]:
        rows = self._db.execute(
            "SELECT * FROM watches WHERE chat_id = ? ORDER BY domain", (chat_id,)
        ).fetchall()
        return [_watch(r) for r in rows]

    def all(self) -> list[Watch]:
        rows = self._db.execute("SELECT * FROM watches ORDER BY domain, chat_id").fetchall()
        return [_watch(r) for r in rows]

    def chats(self) -> list[int]:
        return [r[0] for r in self._db.execute("SELECT DISTINCT chat_id FROM watches")]

    def record(self, chat_id: int, result: Result) -> None:
        """Store a definite answer (FREE or TAKEN) as this chat's last known status."""
        with self._db:
            self._db.execute(
                "UPDATE watches SET status = ?, state = ?, expires = ?, checked_at = ? "
                "WHERE chat_id = ? AND domain = ?",
                (result.status.value, result.state, result.expires, _now(), chat_id, result.domain),
            )

    # -- alarms (repeating reminders for a freed-up name) -----------------

    def arm_alarm(self, chat_id: int, domain: str) -> bool:
        """Start reminding this chat about a freed name. False if already armed."""
        with self._db:
            cur = self._db.execute(
                "INSERT OR IGNORE INTO alarms (chat_id, domain, started_at) VALUES (?, ?, ?)",
                (chat_id, domain, _now()),
            )
        return cur.rowcount == 1

    def disarm_alarm(self, chat_id: int, domain: str) -> bool:
        with self._db:
            cur = self._db.execute(
                "DELETE FROM alarms WHERE chat_id = ? AND domain = ?", (chat_id, domain)
            )
        return cur.rowcount == 1

    def alarms(self) -> list[tuple[int, str, str]]:
        """Every armed alarm as (chat_id, domain, started_at)."""
        return [
            (r["chat_id"], r["domain"], r["started_at"])
            for r in self._db.execute(
                "SELECT chat_id, domain, started_at FROM alarms ORDER BY started_at"
            )
        ]


def _watch(row: sqlite3.Row) -> Watch:
    return Watch(
        chat_id=row["chat_id"],
        domain=row["domain"],
        status=row["status"],
        state=row["state"],
        expires=row["expires"],
        checked_at=row["checked_at"],
    )
