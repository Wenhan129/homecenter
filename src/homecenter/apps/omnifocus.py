"""OmniFocus over its MCP server.

The server answers `query_omnifocus` with one text line per task, e.g.

    • 🚩 付电费 [apZyvgC3o1I] (缴费) [due: 2027-01-02] [planned: 2027-01-02] #blocked [rule: FREQ=MONTHLY]

so this module parses that line format. Some attributes (the repetition rule)
come after the status. A finished occurrence of a repeating task is listed
under the series id plus a suffix, e.g. `apZyvgC3o1I.0`; the series id stays
on the next, still open, occurrence. Task names may themselves contain
brackets and parentheses; the 11-character id is what anchors the parse.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import date
from typing import Any

from ..mcp_client import McpServer
from ..model import Task
from .base import DONE, GONE, OPEN, Link

_LINE = re.compile(
    r"^• (?P<flag>🚩 )?(?P<name>.+) \[(?P<id>[A-Za-z0-9_-]{11}(?:\.\d+)?)\](?: \((?P<project>.*?)\))?"
    r"(?P<attrs>(?: \[[^\]]*\])*)(?: #(?P<status>\w+))?(?P<after>(?: \[[^\]]*\])*)\s*$"
)
_ATTR = re.compile(r"\[(\w+): ([^\]]*)\]")
_FIELDS = ["id", "name", "taskStatus", "dueDate", "plannedDate", "deferDate", "flagged", "projectName",
           "repetitionRule"]


def _date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def parse_tasks(text: str) -> list[Task]:
    tasks = []
    for line in text.splitlines():
        m = _LINE.match(line.strip())
        if not m:
            continue
        attrs = dict(_ATTR.findall((m["attrs"] or "") + (m["after"] or "")))
        tasks.append(
            Task(
                id=m["id"],
                name=m["name"].strip(),
                project=m["project"] or "",
                status=(m["status"] or "").lower(),
                flagged=bool(m["flag"]),
                due=_date(attrs.get("due")),
                planned=_date(attrs.get("planned")),
                defer=_date(attrs.get("defer")),
                repeats="rule" in attrs,
                completed=_date(attrs.get("completed")),
            )
        )
    return tasks


_CREATED_ID = re.compile(r"\(id: ([A-Za-z0-9_-]{11})\)")
# What a kind's action may set on a new task -> the server's argument name.
_CREATE_ARGS = {"title": "name", "note": "note", "due": "dueDate", "defer": "deferDate",
                "planned": "plannedDate", "project": "projectName", "flagged": "flagged", "tags": "tags"}


_REPEATING = "重复任务只能在 OmniFocus 里完成"
_REPEATING_REOPEN = "重复任务今天这一次已在 OmniFocus 完成，只能在 OmniFocus 里撤销"


class OmniFocus:
    name = "omnifocus"

    def __init__(self, server: McpServer, today: Callable[[], date] = date.today):
        self._server = server
        self._today = today  # in the server's timezone, which is the one it writes dates in
        self._open: list[Task] | None = None
        self._done_today: set[str] = set()  # repeating series whose occurrence was finished today
        self.refused: dict[str, str] = {}  # see App.set_state

    async def open_tasks(self) -> list[Task]:
        """Every incomplete task. Fetched once and shared until this object changes something."""
        if self._open is None:
            text = await self._server.call(
                "query_omnifocus", {"entity": "tasks", "fields": _FIELDS, "limit": 1000}
            )
            self._open = parse_tasks(text)
        return self._open

    # ------------------------------------------------------------ App

    async def create(self, payload: dict[str, Any]) -> Link:
        unknown = set(payload) - set(_CREATE_ARGS)
        if unknown or "title" not in payload:
            raise ValueError(f"omnifocus: needs title; unknown keys: {', '.join(sorted(unknown)) or 'none'}")
        args = {_CREATE_ARGS[k]: v for k, v in payload.items()}
        if "flagged" in args:
            args["flagged"] = str(args["flagged"]).lower() in ("true", "1", "yes")
        if isinstance(args.get("tags"), str):
            args["tags"] = [t.strip() for t in args["tags"].split(",") if t.strip()]
        out = await self._server.call("add_omnifocus_task", args)
        found = _CREATED_ID.search(out)
        if not found:
            raise RuntimeError(f"OmniFocus did not confirm the new task: {out[:200]}")
        self._open = None
        return Link(0, self.name, found.group(1), OPEN)

    async def states(self, links: list[Link]) -> dict[str, str]:
        open_tasks = {t.id: t for t in await self.open_tasks()}
        states = {l.ref: OPEN for l in links if l.ref in open_tasks}
        repeating = {ref for ref in states if open_tasks[ref].repeats}
        self._done_today = set()
        if len(states) < len(links) or repeating:
            # Not in the open list: finished, dropped, or deleted. A repeating task is always
            # open (its id moves on to the next occurrence), so look for the occurrence that
            # was finished today. Ask once for both.
            text = await self._server.call("query_omnifocus", {
                "entity": "tasks", "fields": ["id", "name", "taskStatus", "projectName", "completionDate"],
                "includeCompleted": True, "filters": {"status": ["Completed", "Dropped"]},
                "sortBy": "modificationDate", "sortOrder": "desc", "limit": 300,
            })
            closed = parse_tasks(text)
            ended = {t.id: (DONE if t.status == "completed" else GONE) for t in closed}
            today = self._today()
            self._done_today = {
                t.id.split(".")[0] for t in closed
                if "." in t.id and t.status == "completed" and t.completed == today
            } & repeating
            for link in links:
                if link.ref in self._done_today:
                    states[link.ref] = DONE
                elif link.ref not in states and link.ref in ended:
                    states[link.ref] = ended[link.ref]
        return states  # a task found nowhere is left out: we cannot tell what happened to it

    async def set_state(self, changes: list[tuple[Link, str]]) -> set[str]:
        failed: set[str] = set()
        self.refused = {}
        repeating = {t.id for t in self._open or [] if t.repeats}
        for link, state in changes:
            status = {DONE: "completed", OPEN: "incomplete"}.get(state)
            if state == DONE and link.ref in repeating and link.ref not in self._done_today:
                # The server will not complete a repeating task: only the app can file the
                # finished occurrence and schedule the next one.
                self.refused[link.ref] = _REPEATING
                failed.add(link.ref)
                continue
            if state == OPEN and link.ref in self._done_today:
                # Today's occurrence is a separate, finished row now; the series id is already
                # open for the next one. Only the app can take the finished one back.
                self.refused[link.ref] = _REPEATING_REOPEN
                failed.add(link.ref)
                continue
            try:
                if status is None:
                    raise ValueError(f"cannot set an OmniFocus task to {state!r}")
                out = await self._server.call(
                    "edit_item", {"itemType": "task", "id": link.ref, "newStatus": status})
                if "✅" not in out:
                    raise RuntimeError(out[:200])
            except Exception as exc:
                if "repeats" in str(exc):  # the server's own refusal, should our list be stale
                    self.refused[link.ref] = _REPEATING
                failed.add(link.ref)
        self._open = None
        return failed
