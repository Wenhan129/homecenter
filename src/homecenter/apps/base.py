"""What an app must be able to do to take part in dispatch and sync.

An adapter wraps one app. Dispatch needs `create`; sync needs `states` and
`set_state`. Neither the dispatcher nor the heartbeat knows anything else
about the app, so connecting a new one means writing one class like this.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

# The only states sync understands. An app's own vocabulary is translated by its adapter.
OPEN, DONE, GONE = "open", "done", "gone"


@dataclass(frozen=True)
class Link:
    """One app's copy of a thing: where it is, and its state when we last synced."""

    thing_id: int
    app: str
    ref: str  # the app's own id for it
    state: str = OPEN
    container: str | None = None  # where to look for it, if the app needs that (a Craft page)


class App(Protocol):
    name: str

    async def create(self, payload: dict[str, Any]) -> Link:
        """Make a new item from a kind's action. Returns its ref, state and container
        (thing_id is filled in by the caller). Refuses payload keys it does not know."""
        ...

    async def states(self, links: list[Link]) -> dict[str, str]:
        """Current state of each linked item, by ref, in as few requests as possible.
        Leave a ref out when its state cannot be told; say GONE only when sure."""
        ...

    async def set_state(self, changes: list[tuple[Link, str]]) -> set[str]:
        """Write new states. Returns the refs that could NOT be written.

        A ref that will never take that state (OmniFocus will not let the server
        complete a repeating task) is also put in `self.refused` with the reason,
        so sync undoes the change instead of retrying it forever. `refused` is
        optional and describes the last call only."""
        ...
