"""Destinations: where a finished brief goes. Each renders it its own way."""

from __future__ import annotations

from typing import Protocol

from ...apps.base import Link
from ...apps.craft import PageStyle
from ...model import Brief
from ..render import render_craft_blocks, render_markdown
from .registry import Context, Registry


class Destination(Protocol):
    async def publish(self, brief: Brief, previous_ref: str | None, ctx: Context) -> str | None:
        """Publish and return a reference that a later run can use to replace it."""
        ...

    # Optional: `placed(brief, ref, ctx) -> [(item key, Link)]` reports the copies of
    # checkable items this destination created, so they can be kept in sync.


destinations: Registry[Destination] = Registry("destination")


@destinations.register("stdout")
class Stdout:
    """Print the brief as plain markdown."""

    async def publish(self, brief, previous_ref, ctx):
        print(f"# {brief.title} · {brief.day.isoformat()}\n\n{render_markdown(brief)}")
        return None


@destinations.register("craft")
class CraftPage:
    """A styled card page at the top of the day's Craft daily note.

    theme, font, cover_query   how the page looks
    parent                     a document's root block id to write into instead
                               of the daily note, for trying things out
    """

    def __init__(self, theme: str = "start-of-the-day", font: str = "system-rounded",
                 cover_query: str = "calm morning landscape", parent: str | None = None):
        self._style = PageStyle(theme=theme, font=font, cover_query=cover_query)
        self._parent = parent

    async def publish(self, brief, previous_ref, ctx):
        if ctx.craft is None:
            raise RuntimeError("配置里没有 [servers.craft]")
        if previous_ref:
            try:
                await ctx.craft.delete_block(previous_ref)
            except Exception:
                pass  # already removed by hand; the new page replaces it either way
        return await ctx.craft.add_page(
            brief.title, render_craft_blocks(brief), day=brief.day, parent=self._parent, style=self._style
        )

    async def placed(self, brief, ref, ctx) -> list[tuple[str, Link]]:
        """Which task block on the page is which item: matched by the item's link."""
        blocks = await ctx.craft.page_tasks(ref)
        items = [i for s in brief.sections for i in s.items if i.checkable and i.url]
        copies = []
        for block_id, (state, markdown) in blocks.items():
            for item in items:
                if f"]({item.url})" in markdown:
                    copies.append((item.key, Link(0, "craft", block_id, state, container=ref)))
                    break
        return copies
