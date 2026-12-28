"""Dispatch: one thing comes in, and goes to every app its kind names.

    recognise -> plan -> confirm (once) -> create in each app -> record the links

The links recorded here are what lets sync later treat the copies as one thing.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Awaitable, Callable

from .apps.base import App
from .kinds import Action, Kind
from .ledger import Ledger

log = logging.getLogger(__name__)


@dataclass
class Plan:
    """What would be done for one incoming thing. Shown to the user when confirming."""

    kind: Kind
    title: str
    values: dict[str, str]
    actions: list[Action]
    source: str | None = None

    def describe(self) -> str:
        lines = [f"{self.title}  [{self.kind.name}]"]
        for action in self.actions:
            detail = "，".join(f"{k}={v}" for k, v in action.payload.items())
            lines.append(f"  → {action.app}: {detail}")
        return "\n".join(lines)


@dataclass
class Outcome:
    thing_id: int
    created: dict[str, str] = field(default_factory=dict)  # app -> ref
    failed: dict[str, str] = field(default_factory=dict)  # app -> why; queued for retry


Confirm = Callable[[Plan], Awaitable[bool]]


class Dispatcher:
    def __init__(self, kinds: dict[str, Kind], apps: dict[str, App], ledger: Ledger,
                 llm: Any = None, confirm: Confirm | None = None):
        self._kinds, self._apps, self._ledger = kinds, apps, ledger
        self._llm, self._confirm = llm, confirm

    async def plan(self, text: str, *, today: date, source: str | None = None,
                   kind: str | None = None) -> Plan | None:
        """Work out what to do with `text`. None if this source was already handled."""
        if source and self._ledger.thing_from_source(source) is not None:
            return None
        if kind is not None:
            if kind not in self._kinds:
                raise ValueError(f"unknown kind {kind!r}; known: {', '.join(self._kinds)}")
            chosen, values = self._kinds[kind], {"title": text}
        elif self._llm is not None:
            name, values = await self._llm.recognise(text, list(self._kinds.values()), today)
            chosen = self._kinds.get(name, self._kinds["todo"])  # unrecognised: treat as a to-do
            values = {k: v for k, v in values.items() if k in chosen.fields}
            values.setdefault("title", text)
        else:
            chosen, values = self._kinds["todo"], {"title": text}
        values = {**values, "text": text, "source": source or ""}
        title, actions = chosen.render(values)
        return Plan(chosen, title, values, actions, source)

    async def execute(self, plan: Plan) -> Outcome:
        """Create the thing in each app. One app failing does not stop the others."""
        outcome = Outcome(self._ledger.new_thing(plan.kind.name, plan.title, plan.source))
        for action in plan.actions:
            try:
                link = await self._apps[action.app].create(action.payload)
            except Exception as exc:
                log.warning("dispatch to %s failed: %s", action.app, exc)
                self._ledger.add_pending(outcome.thing_id, action.app, action.payload, str(exc))
                outcome.failed[action.app] = str(exc)[:200]
                continue
            self._ledger.link(_owned(link, outcome.thing_id))
            outcome.created[action.app] = link.ref
        return outcome

    async def handle(self, text: str, *, today: date, source: str | None = None,
                     kind: str | None = None) -> tuple[Plan, Outcome | None] | None:
        """The whole path. Returns None for a duplicate, (plan, None) if the user said no."""
        plan = await self.plan(text, today=today, source=source, kind=kind)
        if plan is None:
            return None
        if plan.kind.needs_confirmation() and self._confirm is not None and not await self._confirm(plan):
            return plan, None
        return plan, await self.execute(plan)

    async def retry_pending(self) -> int:
        """Try again the creations that failed earlier. Returns how many now succeeded."""
        done = 0
        for pending_id, thing_id, app, payload in self._ledger.pending():
            if app not in self._apps:
                continue
            try:
                link = await self._apps[app].create(payload)
            except Exception as exc:
                log.warning("retry of %s for thing %s failed: %s", app, thing_id, exc)
                continue
            self._ledger.link(_owned(link, thing_id))
            self._ledger.resolve_pending(pending_id)
            done += 1
        return done


def _owned(link, thing_id: int):
    from dataclasses import replace

    return replace(link, thing_id=thing_id)
