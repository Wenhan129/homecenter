"""Sources: where items come from. A source only fetches; it does not choose.

To connect a new app, add one class here (and a connector if it speaks MCP).
"""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from datetime import date
from typing import Protocol
from urllib.parse import urlparse

import httpx2

from ...model import Item, Task
from .registry import Context, Registry


class Source(Protocol):
    async def fetch(self, ctx: Context) -> list[Item]: ...


sources: Registry[Source] = Registry("source")


# ---------------------------------------------------------------- omnifocus


def task_item(task: Task, day: date) -> Item:
    note, urgent = None, False
    if task.due:
        late = (day - task.due).days
        if late > 0:
            note, urgent = f"逾期 {late} 天", True
        elif late == 0:
            note, urgent = "今天截止", True
        else:
            note = f"截止 {task.due.month}/{task.due.day}"
    tag = task.project if task.project and not task.is_project_root else None
    return Item(
        key=f"omnifocus:{task.id}", title=task.name, url=task.url, note=note,
        tag=tag, urgent=urgent, checkable=True, task=task,
    )


@sources.register("omnifocus")
class OmniFocusTasks:
    """Every open OmniFocus task. Narrow it down with a `filter` step."""

    def __init__(self, include_project_roots: bool = False):
        self.include_project_roots = include_project_roots

    async def fetch(self, ctx: Context) -> list[Item]:
        if ctx.omnifocus is None:
            raise RuntimeError("配置里没有 [servers.omnifocus]")
        tasks = await ctx.omnifocus.open_tasks()
        return [task_item(t, ctx.day) for t in tasks if self.include_project_roots or not t.is_project_root]


# ---------------------------------------------------------------------- rss

_TAGS = re.compile(r"<[^>]+>")
_SPACE = re.compile(r"\s+")


def _plain(text: str | None, limit: int = 600) -> str:
    """Feed descriptions are HTML; the model and the brief want short plain text."""
    return _SPACE.sub(" ", html.unescape(_TAGS.sub(" ", text or ""))).strip()[:limit]


def parse_feed(xml: str, source: str = "") -> list[Item]:
    """Entries of an RSS 2.0 or Atom document, in feed order."""
    items = []
    for node in ET.fromstring(xml).iter():
        if node.tag.rsplit("}", 1)[-1] not in ("item", "entry"):
            continue
        title, link, summary = "", "", ""
        for child in node:
            name = child.tag.rsplit("}", 1)[-1]
            if name == "title":
                title = _plain(child.text, 200)
            elif name == "link" and not link:
                link = child.get("href") or (child.text or "").strip()
            elif name in ("description", "summary", "content", "encoded") and not summary:
                summary = _plain("".join(child.itertext()))
        if title:
            items.append(Item(key=f"rss:{link or title}", title=title, url=link or None,
                              tag=source or None, body=summary or None))
    return items


async def http_get(url: str) -> str:
    async with httpx2.AsyncClient(timeout=20, follow_redirects=True) as http:
        response = await http.get(url)
        response.raise_for_status()
        return response.text


@sources.register("rss")
class RssFeeds:
    """The newest entries of some RSS/Atom feeds. A feed that fails is skipped."""

    def __init__(self, feeds: list[str], per_feed: int = 10):
        self.feeds = feeds
        self.per_feed = per_feed

    async def fetch(self, ctx: Context) -> list[Item]:
        items: list[Item] = []
        errors: list[str] = []
        for url in self.feeds:
            name = urlparse(url).netloc.removeprefix("www.")
            try:
                items.extend(parse_feed(await http_get(url), name)[: self.per_feed])
            except Exception as exc:
                errors.append(f"{name}: {str(exc)[:80]}")
        if self.feeds and not items:
            raise RuntimeError("一个源都没取到（" + "；".join(errors) + "）")
        return items
