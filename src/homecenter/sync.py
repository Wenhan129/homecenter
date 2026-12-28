"""The heartbeat: keep every copy of a thing in the same state.

Each beat does four steps and calls no model:

    look     ask each app, once, for the current state of its linked items
    compare  against the state the ledger recorded at the last sync
    pass on  write the winning state to the copies that differ; where an app
             refuses it for good (a repeating OmniFocus task), put the other
             copies back to that app's state instead
    record   only when every copy of a thing agrees, store the new state

Recording last is what makes a failed write harmless: the change is seen
again on the next beat and passed on then.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date

from .apps.base import DONE, GONE, OPEN, App, Link
from .ledger import Ledger

log = logging.getLogger(__name__)


@dataclass
class Beat:
    """What one heartbeat did."""

    changes: list[tuple[str, str, str, list[str]]] = field(default_factory=list)  # title, state, from, to
    failed: list[tuple[str, str]] = field(default_factory=list)  # title, app that could not be written
    gone: list[tuple[str, str]] = field(default_factory=list)  # title, app where the copy disappeared
    refused: list[tuple[str, str, str]] = field(default_factory=list)  # title, app that refused, why
    unreachable: list[str] = field(default_factory=list)  # apps skipped this beat

    def summary(self) -> str:
        lines = [f"{title}: {state}（{origin} → {'、'.join(to)}）" for title, state, origin, to in self.changes]
        lines += [f"{title}: 没写进 {app}，下次再试" for title, app in self.failed]
        lines += [f"{title}: 在 {app} 里不见了，不再同步这一份" for title, app in self.gone]
        lines += [f"{title}: {app} 不接受（{why}），已撤回别处的改动" for title, app, why in self.refused]
        lines += [f"{app}: 这次连不上，跳过" for app in self.unreachable]
        return "\n".join(lines) or "没有变化。"


async def heartbeat(ledger: Ledger, apps: dict[str, App], today: date, priority: list[str] = ()) -> Beat:
    """One pass. `priority` lists apps from most to least trusted; on a conflict the first wins."""
    beat = Beat()
    rank = {name: n for n, name in enumerate(priority)}
    groups = ledger.links_to_sync(today)

    # look: one request per app
    current: dict[tuple[str, str], str] = {}
    by_app: dict[str, list[Link]] = {}
    for links in groups.values():
        for link in links:
            by_app.setdefault(link.app, []).append(link)
    for name, links in by_app.items():
        try:
            if name not in apps:
                raise RuntimeError("not connected")
            states = await apps[name].states(links)
        except Exception as exc:
            log.warning("sync: %s unreachable: %s", name, exc)
            beat.unreachable.append(name)
            continue
        current.update({(name, ref): state for ref, state in states.items()})

    # compare
    writes: dict[str, list[tuple[Link, str]]] = {}
    decided: list[tuple[int, list[Link], str, Link | None]] = []
    for thing_id, links in groups.items():
        for link in links:
            if current.get((link.app, link.ref)) == GONE:
                ledger.stop_syncing(link, GONE)  # never passed on: we do not delete on the user's behalf
                beat.gone.append((ledger.title_of(thing_id), link.app))
        seen = [l for l in links if current.get((l.app, l.ref)) in (OPEN, DONE)]
        if len(seen) < 2:
            continue  # nothing to line up with this beat
        by_trust = sorted(seen, key=lambda l: (rank.get(l.app, len(rank)), l.app, l.ref))
        changed = [l for l in by_trust if current[(l.app, l.ref)] != l.state]
        winner = (changed or by_trust)[0]
        target = current[(winner.app, winner.ref)]
        for link in seen:
            if current[(link.app, link.ref)] != target:
                writes.setdefault(link.app, []).append((link, target))
        decided.append((thing_id, seen, target, winner if changed else None))

    # pass on: one batch per app
    not_written: set[tuple[str, str]] = set()
    refused: dict[tuple[str, str], str] = {}

    async def write(batches: dict[str, list[tuple[Link, str]]]) -> None:
        for name, changes in batches.items():
            try:
                failed = await apps[name].set_state(changes)
            except Exception as exc:
                log.warning("sync: writing to %s failed: %s", name, exc)
                failed = {link.ref for link, _ in changes}
            why = getattr(apps[name], "refused", None) or {}
            refused.update({(name, ref): why[ref] for ref in failed if ref in why})
            not_written.update((name, ref) for ref in failed if ref not in why)

    await write(writes)

    # undo: a copy that will never take the new state keeps its own, and the rest follow it
    undo: dict[str, list[tuple[Link, str]]] = {}
    undone: set[int] = set()
    for n, (thing_id, seen, target, winner) in enumerate(decided):
        stuck = next((l for l in seen if (l.app, l.ref) in refused), None)
        if stuck is None:
            continue
        back = current[(stuck.app, stuck.ref)]
        for link in seen:
            if current[(link.app, link.ref)] != back:
                undo.setdefault(link.app, []).append((link, back))
        beat.refused.append((ledger.title_of(thing_id), stuck.app, refused[(stuck.app, stuck.ref)]))
        decided[n] = (thing_id, seen, back, None)
        undone.add(thing_id)
    if undo:
        await write(undo)

    # record
    for thing_id, seen, target, winner in decided:
        title = ledger.title_of(thing_id)
        wrote = [l for l in seen if current[(l.app, l.ref)] != target]
        bad = [l for l in wrote if (l.app, l.ref) in not_written]
        for link in bad:
            beat.failed.append((title, link.app))
        if not bad:
            ledger.set_states(seen, target)
        ok = [l.app for l in wrote if l not in bad]
        if ok and thing_id not in undone:
            beat.changes.append((title, target, winner.app if winner else "修复", ok))
    return beat
