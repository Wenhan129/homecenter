"""SQLite state: what each day's brief listed, and where it was published."""

from __future__ import annotations

import sqlite3
from datetime import date
from pathlib import Path

from .model import Brief

_SCHEMA = """
CREATE TABLE IF NOT EXISTS brief_runs (
    day TEXT PRIMARY KEY,
    sink_ref TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS brief_items (
    day TEXT NOT NULL,
    section TEXT NOT NULL,
    key TEXT NOT NULL,
    title TEXT NOT NULL,
    PRIMARY KEY (day, section, key)
);
"""


class Store:
    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path))
        self._db.executescript(_SCHEMA)

    def close(self) -> None:
        self._db.close()

    def sink_ref(self, day: date) -> str | None:
        """Where this day's brief was last published, so a re-run replaces it."""
        row = self._db.execute("SELECT sink_ref FROM brief_runs WHERE day = ?", (day.isoformat(),)).fetchone()
        return row[0] if row else None

    def record_brief(self, brief: Brief, sink_ref: str | None) -> None:
        day = brief.day.isoformat()
        with self._db:
            self._db.execute(
                "INSERT INTO brief_runs (day, sink_ref) VALUES (?, ?) "
                "ON CONFLICT(day) DO UPDATE SET sink_ref = excluded.sink_ref, created_at = datetime('now')",
                (day, sink_ref),
            )
            self._db.execute("DELETE FROM brief_items WHERE day = ?", (day,))
            self._db.executemany(
                "INSERT OR IGNORE INTO brief_items (day, section, key, title) VALUES (?, ?, ?, ?)",
                [(day, s.name, i.key, i.title) for s in brief.sections for i in s.items],
            )

    def seen_keys(self, before: date) -> set[str]:
        """Every item key that a brief on an earlier day listed."""
        rows = self._db.execute("SELECT DISTINCT key FROM brief_items WHERE day < ?", (before.isoformat(),))
        return {r[0] for r in rows}

    def previous_brief_keys(self, before: date, sections: list[str] | None = None) -> set[str]:
        """Item keys of the most recent brief before `before`, optionally only some of its sections."""
        row = self._db.execute(
            "SELECT MAX(day) FROM brief_runs WHERE day < ?", (before.isoformat(),)
        ).fetchone()
        if not row or not row[0]:
            return set()
        rows = self._db.execute("SELECT section, key FROM brief_items WHERE day = ?", (row[0],))
        return {key for section, key in rows if sections is None or section in sections}
