"""The daily-brief pipeline as a LangGraph graph.

    collect -> derive -> render -> publish -> record

`collect` runs every slot concurrently; `derive` lets slots build on what the
others found. One failing slot costs only its own section.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import date
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from .model import Brief, Section
from .render import render_brief
from .sinks import Sink
from .slots import Slot, SlotContext
from .store import Store

log = logging.getLogger(__name__)


class BriefState(TypedDict, total=False):
    sections: dict[str, Section]
    brief: Brief
    markdown: str
    sink_ref: str | None


@dataclass
class BriefRuntime:
    day: date
    title: str
    slots: list[Slot]
    ctx: SlotContext
    sink: Sink
    store: Store | None = None


def _dedupe(slots: list[Slot], sections: dict[str, Section]) -> None:
    """In display order, an exclusive slot's items are dropped from the slots after it."""
    claimed: set[str] = set()
    for slot in slots:
        section = sections.get(slot.name)
        if section is None or not slot.exclusive:
            continue
        section.items = [i for i in section.items if i.key not in claimed]
        claimed.update(i.key for i in section.items)


def build_brief_graph(rt: BriefRuntime):
    async def _run(slot: Slot, hook, *args) -> Section | None:
        try:
            return await hook(*args)
        except Exception as exc:
            log.warning("slot %s failed: %s", slot.name, exc)
            log.debug("slot %s traceback", slot.name, exc_info=True)
            return slot.section(error=str(exc)[:200])

    async def collect(state: BriefState) -> BriefState:
        results = await asyncio.gather(*(_run(s, s.collect, rt.ctx) for s in rt.slots))
        sections = {s.name: r for s, r in zip(rt.slots, results) if r is not None}
        _dedupe(rt.slots, sections)
        return {"sections": sections}

    async def derive(state: BriefState) -> BriefState:
        sections = dict(state["sections"])
        collected = list(sections.values())
        for slot in rt.slots:
            derived = await _run(slot, slot.derive, rt.ctx, collected)
            if derived is not None:
                sections[slot.name] = derived
        ordered = [sections[s.name] for s in rt.slots if s.name in sections]
        return {"sections": sections, "brief": Brief(day=rt.day, title=rt.title, sections=ordered)}

    async def render(state: BriefState) -> BriefState:
        numbered = frozenset(s.name for s in rt.slots if s.type == "focus")
        return {"markdown": render_brief(state["brief"], numbered)}

    async def publish(state: BriefState) -> BriefState:
        previous = rt.store.sink_ref(rt.day) if rt.store else None
        return {"sink_ref": await rt.sink.publish(state["brief"], state["markdown"], previous)}

    async def record(state: BriefState) -> BriefState:
        if rt.store:
            rt.store.record_brief(state["brief"], state.get("sink_ref"))
        return {}

    graph = StateGraph(BriefState)
    for name, node in [("collect", collect), ("derive", derive), ("render", render),
                       ("publish", publish), ("record", record)]:
        graph.add_node(name, node)
    graph.add_edge(START, "collect")
    graph.add_edge("collect", "derive")
    graph.add_edge("derive", "render")
    graph.add_edge("render", "publish")
    graph.add_edge("publish", "record")
    graph.add_edge("record", END)
    return graph.compile()


async def run_brief(rt: BriefRuntime) -> BriefState:
    return await build_brief_graph(rt).ainvoke({})
