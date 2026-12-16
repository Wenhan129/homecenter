"""Slots that list OmniFocus tasks. They share one fetch of the open tasks."""

from __future__ import annotations

from datetime import date

from ..model import Item, Section, Task
from .base import Slot, SlotContext, register


def task_item(task: Task, day: date) -> Item:
    note, urgent = None, False
    if task.due:
        late = (day - task.due).days
        if late > 0:
            note, urgent = f"逾期 {late} 天", True
        elif late == 0:
            note, urgent = "今天截止", True
        else:
            note = f"截止 {task.due.month}/{task.due.day}"
    tag = task.project if task.project and not task.is_project_root else None
    return Item(
        key=f"omnifocus:{task.id}", title=task.name, url=task.url, note=note,
        tag=tag, urgent=urgent, checkable=True, task=task,
    )


def _started(task: Task, day: date) -> bool:
    return task.defer is None or task.defer <= day


def _by_urgency(task: Task) -> tuple:
    return (task.due or date.max, not task.flagged, task.name)


class _TaskSlot(Slot):
    def select(self, tasks: list[Task], ctx: SlotContext) -> list[Task]:
        raise NotImplementedError

    async def collect(self, ctx: SlotContext) -> Section:
        tasks = [t for t in await ctx.omnifocus.open_tasks() if not t.is_project_root]
        chosen = sorted(self.select(tasks, ctx), key=_by_urgency)
        return self.section(items=[task_item(t, ctx.day) for t in chosen[: self.limit]])


@register("omnifocus_today")
class Today(_TaskSlot):
    """Due today or planned for today."""

    default_title = "今天"
    icon = "☀️"

    def select(self, tasks, ctx):
        return [t for t in tasks if t.due == ctx.day or t.planned == ctx.day]


@register("omnifocus_carryover")
class Carryover(_TaskSlot):
    """Overdue, or listed in the previous brief and still open."""

    default_title = "遗留"
    icon = "⏳"

    def select(self, tasks, ctx):
        previous = ctx.store.previous_brief_keys(ctx.day) if ctx.store else set()
        return [
            t
            for t in tasks
            if (t.due and t.due < ctx.day)
            or (t.planned and t.planned < ctx.day)
            or f"omnifocus:{t.id}" in previous
        ]


@register("omnifocus_flagged")
class Flagged(_TaskSlot):
    """Flagged tasks that can be started."""

    default_title = "已标记"
    icon = "🚩"

    def select(self, tasks, ctx):
        return [t for t in tasks if t.flagged and _started(t, ctx.day)]


@register("omnifocus_next")
class NextActions(_TaskSlot):
    """The next action of each project: fills the brief on days with few dated tasks."""

    default_title = "各项目下一步"
    icon = "➡️"

    def select(self, tasks, ctx):
        return [t for t in tasks if t.status == "next" and _started(t, ctx.day)]
