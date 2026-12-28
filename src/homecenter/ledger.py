"""The ledger: one SQLite file that remembers which items in which apps are the same thing.

    things    one row per thing: a task, a bill, ...
    links     one row per copy of a thing in an app, with its state at the last sync
    pending   creations that failed and should be tried again
    brief_*   what each day's brief listed, and where it was published

Sync works by comparing what apps report now with `links.state`; that column
is only updated after every copy of the thing has been brought into line.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date
from pathlib import Path

from .apps.base import OPEN, Link
from .model import Brief

_SCHEMA = """
CREATE TABLE IF NOT EXISTS things (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    source TEXT UNIQUE,            -- where it came from, e.g. "gmail:<message id>"; NULL if typed in
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS links (
    app TEXT NOT NULL,
    ref TEXT NOT NULL,
    thing_id INTEGER NOT NULL REFERENCES things(id),
    state TEXT NOT NULL,
    container TEXT,
    sync_until TEXT,               -- last day this copy is kept in sync; NULL = no end
    PRIMARY KEY (app, ref)
);
CREATE INDEX IF NOT EXISTS links_thing ON links(thing_id);
CREATE TABLE IF NOT EXISTS pending (
    id INTEGER PRIMARY KEY,
    thing_id INTEGER NOT NULL REFERENCES things(id),
    app TEXT NOT NULL,
    payload TEXT NOT NULL,
    error TEXT
);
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


class Ledger:
    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path))
        self._db.executescript(_SCHEMA)

    def close(self) -> None:
        self._db.close()

    # ------------------------------------------------------------ things and links

    def new_thing(self, kind: str, title: str, source: str | None = None) -> int:
        with self._db:
            return self._db.execute(
                "INSERT INTO things (kind, title, source) VALUES (?, ?, ?)", (kind, title, source)
            ).lastrowid

    def thing_from_source(self, source: str) -> int | None:
        row = self._db.execute("SELECT id FROM things WHERE source = ?", (source,)).fetchone()
        return row[0] if row else None

    def thing_for(self, app: str, ref: str, *, kind: str, title: str) -> int:
        """The thing this app item belongs to, creating one (with this first link) if it is new."""
        row = self._db.execute("SELECT thing_id FROM links WHERE app = ? AND ref = ?", (app, ref)).fetchone()
        if row:
            return row[0]
        thing_id = self.new_thing(kind, title)
        self.link(Link(thing_id, app, ref))
        return thing_id

    def link(self, link: Link, sync_until: date | None = None) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO links (app, ref, thing_id, state, container, sync_until) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(app, ref) DO UPDATE SET thing_id = excluded.thing_id, state = excluded.state, "
                "container = excluded.container, sync_until = excluded.sync_until",
                (link.app, link.ref, link.thing_id, link.state, link.container,
                 sync_until.isoformat() if sync_until else None),
            )

    def links_of(self, thing_id: int) -> list[Link]:
        rows = self._db.execute(
            "SELECT thing_id, app, ref, state, container FROM links WHERE thing_id = ? ORDER BY app, ref",
            (thing_id,))
        return [Link(*r) for r in rows]

    def links_to_sync(self, today: date) -> dict[int, list[Link]]:
        """Things that currently have copies in more than one place, with those copies."""
        rows = self._db.execute(
            "SELECT thing_id, app, ref, state, container FROM links "
            "WHERE sync_until IS NULL OR sync_until >= ? ORDER BY thing_id, app, ref", (today.isoformat(),))
        groups: dict[int, list[Link]] = {}
        for row in rows:
            groups.setdefault(row[0], []).append(Link(*row))
        return {thing: links for thing, links in groups.items() if len(links) > 1}

    def set_states(self, links: list[Link], state: str) -> None:
        with self._db:
            self._db.executemany("UPDATE links SET state = ? WHERE app = ? AND ref = ?",
                                 [(state, l.app, l.ref) for l in links])

    def stop_syncing(self, link: Link, state: str) -> None:
        """This copy is gone from its app: remember that, and leave it out of future syncs."""
        with self._db:
            self._db.execute("UPDATE links SET state = ?, sync_until = '0000-00-00' WHERE app = ? AND ref = ?",
                             (state, link.app, link.ref))

    def drop_container(self, app: str, container: str) -> None:
        """Forget the copies that lived in something we have just replaced (an old brief page)."""
        with self._db:
            self._db.execute("DELETE FROM links WHERE app = ? AND container = ?", (app, container))

    def last_thing_id(self) -> int:
        """Grows whenever a thing is added, from any process (an `add` while `run` runs)."""
        return self._db.execute("SELECT COALESCE(MAX(id), 0) FROM things").fetchone()[0]

    def title_of(self, thing_id: int) -> str:
        row = self._db.execute("SELECT title FROM things WHERE id = ?", (thing_id,)).fetchone()
        return row[0] if row else ""

    # ------------------------------------------------------------ failed creations

    def add_pending(self, thing_id: int, app: str, payload: dict, error: str) -> None:
        with self._db:
            self._db.execute("INSERT INTO pending (thing_id, app, payload, error) VALUES (?, ?, ?, ?)",
                             (thing_id, app, json.dumps(payload, ensure_ascii=False), error[:200]))

    def pending(self) -> list[tuple[int, int, str, dict]]:
        rows = self._db.execute("SELECT id, thing_id, app, payload FROM pending ORDER BY id")
        return [(r[0], r[1], r[2], json.loads(r[3])) for r in rows]

    def resolve_pending(self, pending_id: int) -> None:
        with self._db:
            self._db.execute("DELETE FROM pending WHERE id = ?", (pending_id,))

    # ------------------------------------------------------------ briefs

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
