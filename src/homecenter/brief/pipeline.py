"""The daily-brief flow as a LangGraph graph. It is a straight line:

    fetch -> assemble -> publish -> record

`fetch` asks every source at once. `assemble` runs each section's steps, top
to bottom, then fills the sections that gather from others. One failing
section costs only itself. `record` also links each published task to the
item it came from, which is what lets the heartbeat sync them.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import date
from dataclasses import replace
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from .blocks import Context, Destination
from ..model import Brief, Item, Section
from .sections import SectionSpec
from ..ledger import Ledger

log = logging.getLogger(__name__)


class BriefState(TypedDict, total=False):
    fetched: dict[str, list[Item] | Exception]
    sections: dict[str, Section]
    brief: Brief
    ref: str | None
    previous_ref: str | None


@dataclass
class BriefRuntime:
    day: date
    title: str
    sections: list[SectionSpec]
    ctx: Context
    destination: Destination
    ledger: Ledger | None = None


def build_brief_graph(rt: BriefRuntime):
    async def fetch(state: BriefState) -> BriefState:
        with_source = [s for s in rt.sections if s.source is not None]
        results = await asyncio.gather(*(s.source.fetch(rt.ctx) for s in with_source), return_exceptions=True)
        return {"fetched": {s.name: r for s, r in zip(with_source, results)}}

    async def _finish(spec: SectionSpec, items: list[Item]) -> Section:
        try:
            for step in spec.steps:
                items = await step.apply(items, rt.ctx)
            return spec.section(items=items)
        except Exception as exc:
            return _failed(spec, exc)

    def _failed(spec: SectionSpec, exc: BaseException) -> Section:
        log.warning("section %s failed: %s", spec.name, exc)
        log.debug("section %s traceback", spec.name, exc_info=exc)
        return spec.section(error=str(exc)[:200])

    async def assemble(state: BriefState) -> BriefState:
        sections: dict[str, Section] = {}
        claimed: set[str] = set()  # items a section above already shows
        for spec in rt.sections:
            if spec.gather:
                continue
            if spec.text is not None:
                sections[spec.name] = spec.section(text=spec.text)
                continue
            got = state["fetched"][spec.name]
            if isinstance(got, BaseException):
                sections[spec.name] = _failed(spec, got)
                continue
            section = await _finish(spec, [i for i in got if i.key not in claimed])
            if spec.exclusive:
                claimed.update(i.key for i in section.items)
            sections[spec.name] = section
        for spec in rt.sections:
            if not spec.gather:
                continue
            gathered: dict[str, Item] = {}
            for name in spec.gather:
                for item in sections[name].items:
                    gathered.setdefault(item.key, item)
            sections[spec.name] = await _finish(spec, list(gathered.values()))
        ordered = [sections[s.name] for s in rt.sections]
        return {"sections": sections, "brief": Brief(day=rt.day, title=rt.title, sections=ordered)}

    async def publish(state: BriefState) -> BriefState:
        previous = rt.ledger.sink_ref(rt.day) if rt.ledger else None
        ref = await rt.destination.publish(state["brief"], previous, rt.ctx)
        return {"ref": ref, "previous_ref": previous}

    async def record(state: BriefState) -> BriefState:
        if not rt.ledger:
            return {}
        brief, ref, previous = state["brief"], state.get("ref"), state.get("previous_ref")
        rt.ledger.record_brief(brief, ref)
        # Tell the ledger where each task now also lives, so sync can keep the copies in step.
        placed = getattr(rt.destination, "placed", None)
        if placed is None or ref is None:
            return {}
        try:
            copies = await placed(brief, ref, rt.ctx)
        except Exception as exc:
            log.warning("could not read back the published brief; its tasks will not sync: %s", exc)
            return {}
        titles = {i.key: i.title for s in brief.sections for i in s.items}
        for key, link in copies:
            app, _, item_ref = key.partition(":")
            thing = rt.ledger.thing_for(app, item_ref, kind="todo", title=titles.get(key, ""))
            rt.ledger.link(replace(link, thing_id=thing), sync_until=rt.day)
        if previous and previous != ref:
            rt.ledger.drop_container(copies[0][1].app if copies else "craft", previous)
        return {}

    graph = StateGraph(BriefState)
    names = ["fetch", "assemble", "publish", "record"]
    for name, node in zip(names, [fetch, assemble, publish, record]):
        graph.add_node(name, node)
    for a, b in zip([START, *names], [*names, END]):
        graph.add_edge(a, b)
    return graph.compile()


async def run_brief(rt: BriefRuntime) -> BriefState:
    return await build_brief_graph(rt).ainvoke({})
