"""A brief section, as written in the config: where its items come from and what is done to them.

A section gets its content in exactly one of three ways:

    source = { type = "...", ... }   fetched from one source
    from = ["today", "flagged"]      gathered from other sections of this brief
    text = "..."                     fixed text

and then runs its `steps` over the items, in the order written.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .blocks import Source, Step, sources, steps
from ..model import Section

LAYOUTS = ("list", "focus", "cards", "digest")
_KEYS = {"name", "title", "icon", "layout", "source", "from", "text", "steps", "exclusive"}


@dataclass
class SectionSpec:
    name: str
    title: str
    icon: str = ""
    layout: str = "list"
    source: Source | None = None
    gather: list[str] = field(default_factory=list)  # `from` in the config
    text: str | None = None
    steps: list[Step] = field(default_factory=list)
    # An exclusive section claims its items: sections below it will not repeat them.
    exclusive: bool = True

    def section(self, **content: Any) -> Section:
        return Section(name=self.name, title=self.title, icon=self.icon, layout=self.layout, **content)


def build_sections(raw: list[dict[str, Any]]) -> list[SectionSpec]:
    """Turn `[[brief.sections]]` into specs, refusing anything misspelt or ambiguous."""
    specs: list[SectionSpec] = []
    for index, entry in enumerate(raw, 1):
        where = f"brief.sections[{index}]"
        if "title" not in entry:
            raise ValueError(f"{where}: needs a title")
        name = entry.get("name", entry["title"])
        where = f"section {name!r}"
        unknown = set(entry) - _KEYS
        if unknown:
            raise ValueError(f"{where}: unknown option {', '.join(sorted(unknown))}")
        given = [k for k in ("source", "from", "text") if k in entry]
        if len(given) != 1:
            raise ValueError(f"{where}: give exactly one of source, from, text (got {', '.join(given) or 'none'})")
        layout = entry.get("layout", "list")
        if layout not in LAYOUTS:
            raise ValueError(f"{where}: layout must be one of {', '.join(LAYOUTS)}")
        specs.append(SectionSpec(
            name=name, title=entry["title"], icon=entry.get("icon", ""), layout=layout,
            source=sources.build(entry["source"], where) if "source" in entry else None,
            gather=list(entry.get("from", [])),
            text=entry.get("text"),
            steps=[steps.build(s, where) for s in entry.get("steps", [])],
            exclusive=entry.get("exclusive", "from" not in entry),
        ))
    by_name = {s.name: s for s in specs}
    if len(by_name) != len(specs):
        raise ValueError("brief.sections: two sections share a name; give one of them a `name`")
    for spec in specs:
        for other in spec.gather:
            if other not in by_name:
                raise ValueError(f"section {spec.name!r}: from names an unknown section {other!r}")
            if by_name[other].gather:
                raise ValueError(f"section {spec.name!r}: from cannot name {other!r}, which itself uses from")
    return specs
