"""Slots: the pluggable sections of the daily brief.

A slot is a class registered under a type name. The config file lists which
slots appear and in what order; each entry's extra keys become the slot's
options. Adding a new kind of section (news, weather, a calendar) means
writing one class here and one entry in the config, nothing else.

A slot has two hooks, both optional:

- `collect(ctx)` fetches its own content. All slots collect concurrently.
- `derive(ctx, sections)` runs afterwards and sees what the other slots
  collected. Use it for sections computed from other sections, such as
  "do these three first".

A slot that raises does not break the brief: its section shows a short error.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable, ClassVar

from ..model import Section

_REGISTRY: dict[str, type["Slot"]] = {}


def register(slot_type: str) -> Callable[[type["Slot"]], type["Slot"]]:
    def decorate(cls: type["Slot"]) -> type["Slot"]:
        if slot_type in _REGISTRY:
            raise ValueError(f"slot type registered twice: {slot_type}")
        cls.type = slot_type
        _REGISTRY[slot_type] = cls
        return cls

    return decorate


def slot_types() -> dict[str, type["Slot"]]:
    return dict(_REGISTRY)


@dataclass
class SlotContext:
    """What a slot may use. Connectors are created by the pipeline and shared."""

    day: date
    omnifocus: Any = None  # connectors.omnifocus.OmniFocus
    store: Any = None  # store.Store
    llm: Any = None  # llm.Llm or None when no model is configured
    extras: dict[str, Any] = field(default_factory=dict)


class Slot:
    type: ClassVar[str] = ""
    default_title: ClassVar[str] = ""
    icon: ClassVar[str] = ""
    #: How sinks should present the section: "list", "focus", "cards" or "digest".
    layout: ClassVar[str] = "list"
    #: Items of an exclusive slot are removed from the slots listed after it,
    #: so one task shows once. Derived summaries set this to False.
    exclusive: ClassVar[bool] = True

    def __init__(self, name: str, title: str | None = None, **options: Any):
        self.name = name
        self.title = title or self.default_title or name
        self.options = options
        self.limit: int | None = options.get("limit")

    def section(self, **kwargs: Any) -> Section:
        return Section(slot=self.name, title=self.title, icon=self.icon, layout=self.layout, **kwargs)

    async def collect(self, ctx: SlotContext) -> Section | None:
        return None

    async def derive(self, ctx: SlotContext, sections: list[Section]) -> Section | None:
        return None


def build_slot(slot_type: str, name: str, title: str | None, options: dict[str, Any]) -> Slot:
    try:
        cls = _REGISTRY[slot_type]
    except KeyError:
        known = ", ".join(sorted(_REGISTRY))
        raise ValueError(f"unknown slot type {slot_type!r}; known types: {known}") from None
    return cls(name, title, **options)
