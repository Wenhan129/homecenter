"""Craft over its MCP link. Craft's tools take one command string each."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date

from typing import Any

from ..mcp_client import McpServer
from .base import DONE, GONE, OPEN, Link

_BLOCK_ID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_UNSPLASH = re.compile(r"URL: (\S+)\s+Attribution: (.+)")


def _json_arg(value: object) -> str:
    """A JSON value as one single-quoted argument of a Craft command.

    Craft's command parser has no escape for a quote inside a quoted string,
    so apostrophes are written as JSON unicode escapes instead.
    """
    return "'" + json.dumps(value, ensure_ascii=False).replace("'", "\\u0027") + "'"


@dataclass(frozen=True)
class PageStyle:
    theme: str | None = None
    font: str | None = None
    cover_query: str | None = None  # Unsplash search; a different photo each day


_TASK_STATES = {"todo": OPEN, "done": DONE, "canceled": GONE}


class Craft:
    name = "craft"

    def __init__(self, server: McpServer):
        self._server = server

    async def read(self, command: str) -> str:
        return await self._server.call("craft_read", {"command": command})

    async def write(self, command: str) -> str:
        return await self._server.call("craft_write", {"command": command})

    async def delete_block(self, block_id: str) -> None:
        await self.write(f"blocks delete --id {block_id}")

    async def add_page(
        self, title: str, blocks: list[dict], *, day: date | None, parent: str | None,
        style: PageStyle = PageStyle(),
    ) -> str:
        """Add a card page at the top of a daily note or a document; return its block id."""
        target = f"--date {day.isoformat()}" if parent is None else f"--id {parent}"
        page = {"type": "page", "textStyle": "card", "markdown": title, "content": blocks}
        out = await self.write(f"blocks add {target} --position start --json {_json_arg(page)}")
        found = _BLOCK_ID.search(out)
        if not found:
            raise RuntimeError(f"Craft did not return the new page's id: {out[:200]}")
        page_id = found.group(0)
        await self._style(page_id, style, day)
        return page_id

    async def _style(self, page_id: str, style: PageStyle, day: date | None) -> None:
        """Looks are a bonus: a failure here must not cost the brief itself."""
        flags = ""
        if style.theme:
            flags += f" --theme-id {style.theme}"
        if style.font:
            flags += f" --font {style.font}"
        try:
            if flags:
                await self.write(f"blocks update --id {page_id}{flags}")
            if style.cover_query:
                photos = _UNSPLASH.findall(await self.read(f"blocks search-unsplash {json.dumps(style.cover_query)}"))
                if photos:
                    url, credit = photos[(day.toordinal() if day else 0) % len(photos)]
                    await self.write(
                        f"blocks update --id {page_id} --cover-url {json.dumps(url)} "
                        f"--cover-attribution {json.dumps(credit.strip())}"
                    )
        except Exception:
            pass

    # ------------------------------------------------------------ App

    async def page_tasks(self, page_id: str) -> dict[str, tuple[str, str]]:
        """The task blocks of a page: block id -> (state, markdown). One request."""
        out = await self.read(f"blocks get {page_id} --format json --depth 3")
        tasks: dict[str, tuple[str, str]] = {}

        def walk(block: dict) -> None:
            info = block.get("taskInfo")
            if info and "id" in block:
                tasks[block["id"]] = (_TASK_STATES.get(info.get("state"), OPEN), block.get("markdown", ""))
            for child in block.get("content") or []:
                if isinstance(child, dict):
                    walk(child)

        for root in json.loads(out).get("data", []):
            walk(root)
        return tasks

    async def create(self, payload: dict[str, Any]) -> Link:
        """A task block in a daily note (`date`, default today) or a document (`parent`)."""
        unknown = set(payload) - {"title", "date", "parent"}
        if unknown or "title" not in payload:
            raise ValueError(f"craft: needs title; unknown keys: {', '.join(sorted(unknown)) or 'none'}")
        target = f"--id {payload['parent']}" if payload.get("parent") else f"--date {payload.get('date', 'today')}"
        block = {"type": "text", "listStyle": "task", "taskInfo": {"state": "todo"}, "markdown": payload["title"]}
        out = await self.write(f"blocks add {target} --position end --json {_json_arg(block)}")
        found = _BLOCK_ID.search(out)
        if not found:
            raise RuntimeError(f"Craft did not return the new block's id: {out[:200]}")
        return Link(0, self.name, found.group(0), OPEN, container=found.group(0))

    async def states(self, links: list[Link]) -> dict[str, str]:
        states: dict[str, str] = {}
        for page in sorted({l.container or l.ref for l in links}):
            try:
                tasks = await self.page_tasks(page)
            except Exception:
                continue  # this page could not be read now; say nothing about its blocks
            for link in links:
                if (link.container or link.ref) == page:
                    states[link.ref] = tasks[link.ref][0] if link.ref in tasks else GONE
        return states

    async def set_state(self, changes: list[tuple[Link, str]]) -> set[str]:
        words = {OPEN: "todo", DONE: "done"}
        updates = [{"id": l.ref, "taskInfo": {"state": words[s]}} for l, s in changes if s in words]
        failed = {l.ref for l, s in changes if s not in words}
        if updates:
            try:
                await self.write(f"blocks update --json {_json_arg(updates)}")
            except Exception:
                failed |= {u["id"] for u in updates}
        return failed
