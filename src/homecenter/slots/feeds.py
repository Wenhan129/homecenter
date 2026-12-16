"""Slots that are not tasks: a fixed note, headlines, and a model-written digest."""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from urllib.parse import urlparse

import httpx2

from ..model import Item, Section
from .base import Slot, SlotContext, register

_TAGS = re.compile(r"<[^>]+>")
_SPACE = re.compile(r"\s+")


@dataclass(frozen=True)
class FeedEntry:
    title: str
    link: str
    summary: str = ""
    source: str = ""

    @property
    def key(self) -> str:
        return f"rss:{self.link or self.title}"


def _plain(text: str | None, limit: int = 600) -> str:
    """Feed descriptions are HTML; the model and the brief want short plain text."""
    return _SPACE.sub(" ", html.unescape(_TAGS.sub(" ", text or ""))).strip()[:limit]


def parse_feed(xml: str, source: str = "") -> list[FeedEntry]:
    """Entries of an RSS 2.0 or Atom document, in feed order."""
    root = ET.fromstring(xml)
    entries = []
    for node in root.iter():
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
            entries.append(FeedEntry(title, link, summary, source))
    return entries


async def fetch_entries(feeds: list[str], per_feed: int) -> list[FeedEntry]:
    """The newest `per_feed` entries of each feed. A feed that fails is skipped."""
    entries: list[FeedEntry] = []
    errors: list[str] = []
    async with httpx2.AsyncClient(timeout=20, follow_redirects=True) as http:
        for url in feeds:
            source = urlparse(url).netloc.removeprefix("www.")
            try:
                response = await http.get(url)
                response.raise_for_status()
                entries.extend(parse_feed(response.text, source)[:per_feed])
            except Exception as exc:
                errors.append(f"{source}: {str(exc)[:80]}")
    if feeds and not entries:
        raise RuntimeError("一个源都没取到（" + "；".join(errors) + "）")
    return entries


@register("note")
class Note(Slot):
    """Fixed text. Option: `text`."""

    async def collect(self, ctx: SlotContext) -> Section | None:
        text = self.options.get("text")
        return self.section(text=text) if text else None


@register("rss")
class Rss(Slot):
    """Latest headlines as link cards. Options: `feeds` (list of URLs), `limit` (default 5)."""

    default_title = "今天要读"
    icon = "📰"
    layout = "cards"

    async def collect(self, ctx: SlotContext) -> Section:
        limit = self.limit or 5
        entries = await fetch_entries(self.options.get("feeds", []), limit)
        return self.section(items=[Item(key=e.key, title=e.title, url=e.link or None) for e in entries[:limit]])


@register("digest")
class Digest(Slot):
    """Reads several feeds and has the model pick and summarise what matters to you.

    Options:
      feeds     list of RSS/Atom URLs
      prompt    what you care about and how to write it up, in your own words
      limit     how many stories to keep (default 5)
      per_feed  how many recent entries to read from each feed (default 10)
      skip_seen leave out stories an earlier brief already showed (default true)

    Without a model configured it falls back to the newest headlines.
    """

    default_title = "今日要闻"
    icon = "📰"
    layout = "digest"

    async def collect(self, ctx: SlotContext) -> Section:
        limit = self.limit or 5
        entries = await fetch_entries(self.options.get("feeds", []), int(self.options.get("per_feed", 10)))
        if self.options.get("skip_seen", True) and ctx.store is not None:
            seen = ctx.store.seen_keys("rss:")
            entries = [e for e in entries if e.key not in seen]
        if not entries:
            return self.section(text="没有新的内容。")
        if ctx.llm is None:
            return self.section(items=[_item(e, e.title, None) for e in entries[:limit]])
        picks = await ctx.llm.digest(entries, self.options.get("prompt", ""), limit)
        return self.section(items=[_item(entries[i], title, summary) for i, title, summary in picks])


def _item(entry: FeedEntry, title: str, summary: str | None) -> Item:
    return Item(key=entry.key, title=title, url=entry.link or None, note=summary, tag=entry.source or None)
