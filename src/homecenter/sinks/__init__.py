"""Sinks: where a rendered brief is published. Pluggable like slots, but one per run."""

from __future__ import annotations

from typing import Any, Protocol

from ..connectors.craft import Craft
from ..model import Brief


class Sink(Protocol):
    async def publish(self, brief: Brief, markdown: str, previous_ref: str | None) -> str | None:
        """Publish and return a reference that a later run can use to replace it."""
        ...


class StdoutSink:
    async def publish(self, brief, markdown, previous_ref):
        print(f"# {brief.title} · {brief.day.isoformat()}\n\n{markdown}")
        return None


class CraftSink:
    """Writes the brief as a sub-page at the top of the day's daily note.

    Option `parent`: a document's root block id to write into instead of the
    daily note (useful for trying things out).
    """

    def __init__(self, craft: Craft, parent: str | None = None):
        self._craft = craft
        self._parent = parent

    async def publish(self, brief, markdown, previous_ref):
        if previous_ref:
            try:
                await self._craft.delete_block(previous_ref)
            except Exception:
                pass  # already removed by hand; the new page replaces it either way
        return await self._craft.add_page(brief.title, markdown, day=brief.day, parent=self._parent)


def build_sink(kind: str, options: dict[str, Any], craft: Craft | None) -> Sink:
    if kind == "stdout":
        return StdoutSink()
    if kind == "craft":
        if craft is None:
            raise ValueError("the craft sink needs [servers.craft] in the config")
        return CraftSink(craft, parent=options.get("parent"))
    raise ValueError(f"unknown sink: {kind}")
