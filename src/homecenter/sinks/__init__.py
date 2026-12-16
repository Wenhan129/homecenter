"""Sinks: where a brief is published. Each sink renders the brief its own way."""

from __future__ import annotations

from typing import Any, Protocol

from ..connectors.craft import Craft, PageStyle
from ..model import Brief
from ..render import render_craft_blocks, render_markdown


class Sink(Protocol):
    async def publish(self, brief: Brief, previous_ref: str | None) -> str | None:
        """Publish and return a reference that a later run can use to replace it."""
        ...


class StdoutSink:
    async def publish(self, brief, previous_ref):
        print(f"# {brief.title} · {brief.day.isoformat()}\n\n{render_markdown(brief)}")
        return None


class CraftSink:
    """Writes the brief as a styled card page at the top of the day's daily note.

    Options: `theme`, `font`, `cover_query` (looks), and `parent`: a document's
    root block id to write into instead of the daily note, for trying things out.
    """

    def __init__(self, craft: Craft, parent: str | None = None, style: PageStyle = PageStyle()):
        self._craft = craft
        self._parent = parent
        self._style = style

    async def publish(self, brief, previous_ref):
        if previous_ref:
            try:
                await self._craft.delete_block(previous_ref)
            except Exception:
                pass  # already removed by hand; the new page replaces it either way
        return await self._craft.add_page(
            brief.title, render_craft_blocks(brief), day=brief.day, parent=self._parent, style=self._style
        )


def build_sink(kind: str, options: dict[str, Any], craft: Craft | None) -> Sink:
    if kind == "stdout":
        return StdoutSink()
    if kind == "craft":
        if craft is None:
            raise ValueError("the craft sink needs [servers.craft] in the config")
        style = PageStyle(
            theme=options.get("theme", "start-of-the-day"),
            font=options.get("font", "system-rounded"),
            cover_query=options.get("cover_query", "calm morning landscape"),
        )
        return CraftSink(craft, parent=options.get("parent"), style=style)
    raise ValueError(f"unknown sink: {kind}")
