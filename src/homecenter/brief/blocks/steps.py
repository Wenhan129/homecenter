"""Steps: items in, items out. A section's steps run in the order written.

Everything a section does to its items is a step: choosing, ordering, cutting,
and handing them to a model with an instruction written in the config.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import date
from typing import Any, Protocol

from ...model import Item
from .registry import Context, Registry

log = logging.getLogger(__name__)


class Step(Protocol):
    async def apply(self, items: list[Item], ctx: Context) -> list[Item]: ...


steps: Registry[Step] = Registry("step")

_DATE_WORDS = ("today", "overdue", "upcoming", "any", "none")


def _date_matches(value: date | None, word: str, day: date) -> bool:
    if word == "none":
        return value is None
    if value is None:
        return False
    return {"today": value == day, "overdue": value < day, "upcoming": value > day, "any": True}[word]


@steps.register("filter")
class Filter:
    """Keep the items that match every condition given.

    due / planned   "today", "overdue", "upcoming", "any" or "none"
    flagged         true or false
    status          list of OmniFocus statuses, e.g. ["next", "available"]
    started         true keeps tasks whose defer date has passed (or have none)
    tags            keep only these tags (for a task, its project)
    exclude_tags    drop these tags
    carried_from    list of section names; keeps items the previous brief
                    listed in one of those sections
    any             list of condition tables; matching one of them is enough
    """

    def __init__(self, *, due: str | None = None, planned: str | None = None, flagged: bool | None = None,
                 status: list[str] | None = None, started: bool | None = None,
                 tags: list[str] | None = None, exclude_tags: list[str] | None = None,
                 carried_from: list[str] | None = None, any: list[dict[str, Any]] | None = None):
        for name, word in (("due", due), ("planned", planned)):
            if word is not None and word not in _DATE_WORDS:
                raise TypeError(f"{name} must be one of {', '.join(_DATE_WORDS)}; got {word!r}")
        self.due, self.planned, self.flagged, self.started = due, planned, flagged, started
        self.status = [s.lower() for s in status] if status else None
        self.tags, self.exclude_tags, self.carried_from = tags, exclude_tags, carried_from
        self.any = [Filter(**cond) for cond in any] if any else None

    def matches(self, item: Item, ctx: Context) -> bool:
        day = ctx.day
        task = item.task
        checks = [
            self.due is None or (task is not None and _date_matches(task.due, self.due, day)),
            self.planned is None or (task is not None and _date_matches(task.planned, self.planned, day)),
            self.flagged is None or (task is not None and task.flagged == self.flagged),
            self.status is None or (task is not None and task.status in self.status),
            self.started is None
            or (task is not None and (task.defer is None or task.defer <= day) == self.started),
            self.tags is None or item.tag in self.tags,
            self.exclude_tags is None or item.tag not in self.exclude_tags,
            self.carried_from is None or item.key in self._carried(ctx),
            self.any is None or any(cond.matches(item, ctx) for cond in self.any),
        ]
        return all(checks)

    def _carried(self, ctx: Context) -> set[str]:
        if ctx.ledger is None:
            return set()
        return ctx.ledger.previous_brief_keys(ctx.day, self.carried_from)

    async def apply(self, items, ctx):
        return [i for i in items if self.matches(i, ctx)]


@steps.register("unseen")
class Unseen:
    """Drop items that any earlier brief already showed."""

    async def apply(self, items, ctx):
        if ctx.ledger is None:
            return items
        seen = ctx.ledger.seen_keys(before=ctx.day)
        return [i for i in items if i.key not in seen]


@steps.register("sort")
class Sort:
    """Order items. by = "urgency" (soonest due first, then flagged) or "title"."""

    def __init__(self, by: str = "urgency"):
        if by not in ("urgency", "title"):
            raise TypeError(f'by must be "urgency" or "title"; got {by!r}')
        self.by = by

    async def apply(self, items, ctx):
        if self.by == "title":
            return sorted(items, key=lambda i: i.title)

        def urgency(item: Item):
            task = item.task
            return (task.due if task and task.due else date.max, not (task and task.flagged), item.title)

        return sorted(items, key=urgency)


@steps.register("top")
class Top:
    """Keep the first n items."""

    def __init__(self, n: int):
        self.n = n

    async def apply(self, items, ctx):
        return items[: self.n]


@steps.register("llm")
class AskModel:
    """Hand the items to the model with your instruction; it picks, orders and annotates.

    prompt   what you want, in your own words
    limit    the most items it may keep
    rewrite  true lets it write new titles (news); false keeps titles as they are (tasks)

    With no model configured, or if the call fails, items pass through unchanged
    so the section still appears; put a `top` step after it to bound the length.
    """

    def __init__(self, prompt: str, limit: int = 5, rewrite: bool = False):
        self.prompt, self.limit, self.rewrite = prompt, limit, rewrite

    async def apply(self, items, ctx):
        if not items:
            return items
        if ctx.llm is None:
            log.warning("llm step skipped: no model configured")
            return items
        try:
            picks = await ctx.llm.select(items, self.prompt, self.limit, self.rewrite)
        except Exception as exc:  # a model failure must not cost the user their brief
            log.warning("llm step failed, passing items through: %s", exc)
            return items
        return [
            replace(items[index], title=title if self.rewrite and title else items[index].title,
                    note=note or items[index].note, urgent=items[index].urgent and not note)
            for index, title, note in picks
        ]
