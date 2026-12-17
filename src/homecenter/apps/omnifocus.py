"""OmniFocus over its MCP server.

The server answers `query_omnifocus` with one text line per task, e.g.

    • 🚩 付电费 [apZyvgC3o1I] (缴费) [due: 2027-01-02] [planned: 2027-01-02] #blocked

so this module parses that line format. Task names may themselves contain
brackets and parentheses; the 11-character id is what anchors the parse.
"""

from __future__ import annotations

import re
from datetime import date

from typing import Any

from ..mcp_client import McpServer
from ..model import Task
from .base import DONE, GONE, OPEN, Link

_LINE = re.compile(
    r"^• (?P<flag>🚩 )?(?P<name>.+) \[(?P<id>[A-Za-z0-9_-]{11})\](?: \((?P<project>.*?)\))?"
    r"(?P<attrs>(?: \[[^\]]*\])*)(?: #(?P<status>\w+))?\s*$"
)
_ATTR = re.compile(r"\[(\w+): ([^\]]*)\]")
_FIELDS = ["id", "name", "taskStatus", "dueDate", "plannedDate", "deferDate", "flagged", "projectName"]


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
        attrs = dict(_ATTR.findall(m["attrs"] or ""))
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
            )
        )
    return tasks


_CREATED_ID = re.compile(r"\(id: ([A-Za-z0-9_-]{11})\)")
# What a kind's action may set on a new task -> the server's argument name.
_CREATE_ARGS = {"title": "name", "note": "note", "due": "dueDate", "defer": "deferDate",
                "planned": "plannedDate", "project": "projectName", "flagged": "flagged", "tags": "tags"}


class OmniFocus:
    name = "omnifocus"

    def __init__(self, server: McpServer):
        self._server = server
        self._open: list[Task] | None = None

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
        open_ids = {t.id for t in await self.open_tasks()}
        states = {l.ref: OPEN for l in links if l.ref in open_ids}
        if len(states) < len(links):
            # Not in the open list: finished, dropped, or deleted. Ask which, once.
            text = await self._server.call("query_omnifocus", {
                "entity": "tasks", "fields": ["id", "name", "taskStatus", "projectName"],
                "includeCompleted": True, "filters": {"status": ["Completed", "Dropped"]},
                "sortBy": "modificationDate", "sortOrder": "desc", "limit": 300,
            })
            closed = {t.id: (DONE if t.status == "completed" else GONE) for t in parse_tasks(text)}
            for link in links:
                if link.ref not in states and link.ref in closed:
                    states[link.ref] = closed[link.ref]
        return states  # a task found nowhere is left out: we cannot tell what happened to it

    async def set_state(self, changes: list[tuple[Link, str]]) -> set[str]:
        failed: set[str] = set()
        for link, state in changes:
            status = {DONE: "completed", OPEN: "incomplete"}.get(state)
            try:
                if status is None:
                    raise ValueError(f"cannot set an OmniFocus task to {state!r}")
                out = await self._server.call(
                    "edit_item", {"itemType": "task", "id": link.ref, "newStatus": status})
                if "✅" not in out:
                    raise RuntimeError(out[:200])
            except Exception:
                failed.add(link.ref)
        self._open = None
        return failed
