"""OmniFocus over its MCP server.

The server answers `query_omnifocus` with one text line per task, e.g.

    • 🚩 付电费 [apZyvgC3o1I] (缴费) [due: 2027-01-02] [planned: 2027-01-02] #blocked

so this module parses that line format. Task names may themselves contain
brackets and parentheses; the 11-character id is what anchors the parse.
"""

from __future__ import annotations

import re
from datetime import date

from ..mcp_client import McpServer
from ..model import Task

_LINE = re.compile(
    r"^• (?P<flag>🚩 )?(?P<name>.+) \[(?P<id>[A-Za-z0-9_-]{11})\] \((?P<project>.*?)\)"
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
                project=m["project"],
                status=(m["status"] or "").lower(),
                flagged=bool(m["flag"]),
                due=_date(attrs.get("due")),
                planned=_date(attrs.get("planned")),
                defer=_date(attrs.get("defer")),
            )
        )
    return tasks


class OmniFocus:
    def __init__(self, server: McpServer):
        self._server = server
        self._open: list[Task] | None = None

    async def open_tasks(self) -> list[Task]:
        """Every incomplete task. Fetched once per run and shared by all sections."""
        if self._open is None:
            text = await self._server.call(
                "query_omnifocus", {"entity": "tasks", "fields": _FIELDS, "limit": 1000}
            )
            self._open = parse_tasks(text)
        return self._open
