"""'Do these three first': derived from the task sections the other slots collected."""

from __future__ import annotations

import logging
from datetime import date

from ..model import Item, Section
from .base import Slot, SlotContext, register


log = logging.getLogger(__name__)


def _rule_score(item: Item, day: date) -> tuple:
    task = item.task
    days_left = (task.due - day).days if task and task.due else 10_000
    return (days_left, not (task and task.flagged), item.title)


@register("focus")
class Focus(Slot):
    """Options: `count` (default 3), `mode` = "rules" (default) or "llm"."""

    default_title = "今天先做这三件"
    icon = "🎯"
    layout = "focus"
    exclusive = False

    async def derive(self, ctx: SlotContext, sections: list[Section]) -> Section | None:
        count = int(self.options.get("count", 3))
        candidates = [i for s in sections for i in s.items if i.checkable]
        if not candidates:
            return None
        picks = None
        if self.options.get("mode") == "llm" and ctx.llm is not None:
            try:
                picks = await ctx.llm.pick_focus(candidates, ctx.day, count)
            except Exception as exc:  # a model failure must not cost the user their brief
                log.warning("focus: model ranking failed, using rules instead: %s", exc)
        if not picks:
            picks = [(i, None) for i in sorted(candidates, key=lambda i: _rule_score(i, ctx.day))[:count]]
        items = [
            Item(key=i.key, title=i.title, url=i.url, note=reason or i.note, tag=i.tag,
                 urgent=i.urgent and not reason, task=i.task)
            for i, reason in picks
        ]
        return self.section(items=items)
