"""Slots that are not tasks: a fixed note, and headlines from RSS/Atom feeds."""

from __future__ import annotations

import xml.etree.ElementTree as ET

import httpx2

from ..model import Item, Section
from .base import Slot, SlotContext, register


@register("note")
class Note(Slot):
    """Fixed text. Option: `text`."""

    async def collect(self, ctx: SlotContext) -> Section | None:
        text = self.options.get("text")
        return self.section(text=text) if text else None


def parse_feed(xml: str) -> list[tuple[str, str]]:
    """(title, link) pairs from an RSS 2.0 or Atom document, in feed order."""
    root = ET.fromstring(xml)
    entries = []
    for node in root.iter():
        tag = node.tag.rsplit("}", 1)[-1]
        if tag not in ("item", "entry"):
            continue
        title, link = "", ""
        for child in node:
            name = child.tag.rsplit("}", 1)[-1]
            if name == "title":
                title = (child.text or "").strip()
            elif name == "link" and not link:
                link = child.get("href") or (child.text or "").strip()
        if title:
            entries.append((title, link))
    return entries


@register("rss")
class Rss(Slot):
    """Latest headlines. Options: `feeds` (list of URLs), `limit` (per slot, default 5)."""

    default_title = "今天要读"
    icon = "📰"
    layout = "cards"

    async def collect(self, ctx: SlotContext) -> Section:
        limit = self.limit or 5
        items: list[Item] = []
        async with httpx2.AsyncClient(timeout=20, follow_redirects=True) as http:
            for url in self.options.get("feeds", []):
                response = await http.get(url)
                response.raise_for_status()
                for title, link in parse_feed(response.text):
                    items.append(Item(key=f"rss:{link or title}", title=title, url=link or None))
        return self.section(items=items[:limit])
