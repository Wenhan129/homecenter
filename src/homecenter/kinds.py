"""Kinds: what sorts of thing can come in, and where each sort goes.

A kind is written in the config, not in code:

    [[kinds]]
    name = "bill"
    describe = "需要我付款的账单"
    fields = ["payee", "amount", "due", "link"]
    actions = [
      { app = "omnifocus", title = "付{payee}", due = "{due}", note = "{amount} {link}" },
      { app = "ynab", payee = "{payee}", amount = "{amount}", date = "{due}" },
    ]

Recognition fills the fields; each action is then a template that turns the
fields into what one app should create. Everything else about an action is
up to that app's adapter.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

_KEYS = {"name", "describe", "fields", "actions", "title", "confirm"}


@dataclass(frozen=True)
class Action:
    app: str
    payload: dict[str, Any]


@dataclass(frozen=True)
class Kind:
    name: str
    describe: str = ""
    fields: tuple[str, ...] = ("title",)
    actions: tuple[dict[str, Any], ...] = ()
    title: str = "{title}"  # how the thing is named in the ledger and in confirmations
    # Ask before acting? Unset means: only when more than one app is involved.
    confirm: bool | None = None

    def needs_confirmation(self) -> bool:
        return len(self.actions) > 1 if self.confirm is None else self.confirm

    def render(self, values: dict[str, str]) -> tuple[str, list[Action]]:
        """Fill the templates. A setting whose template comes out empty is left unset."""
        filled = defaultdict(str, {k: v for k, v in values.items() if v})
        actions = []
        for template in self.actions:
            payload = {}
            for key, value in template.items():
                if key == "app":
                    continue
                rendered = value.format_map(filled).strip() if isinstance(value, str) else value
                if rendered != "":
                    payload[key] = rendered
            actions.append(Action(template["app"], payload))
        return self.title.format_map(filled).strip() or values.get("text", ""), actions


# With no [[kinds]] in the config there is still one: a plain to-do goes to OmniFocus.
TODO = Kind(
    name="todo",
    describe="普通待办：一件要做的事",
    fields=("title", "due"),
    actions=({"app": "omnifocus", "title": "{title}", "due": "{due}", "note": "{source}"},),
)


def load_kinds(raw: list[dict[str, Any]], apps: set[str] | None = None) -> dict[str, Kind]:
    """Kinds by name, in config order. `apps` (if given) are the adapters that exist."""
    kinds: dict[str, Kind] = {}
    for entry in raw:
        if "name" not in entry:
            raise ValueError("kinds: every kind needs a name")
        where = f"kind {entry['name']!r}"
        unknown = set(entry) - _KEYS
        if unknown:
            raise ValueError(f"{where}: unknown option {', '.join(sorted(unknown))}")
        actions = entry.get("actions", [])
        if not actions:
            raise ValueError(f"{where}: needs at least one action")
        for action in actions:
            if "app" not in action:
                raise ValueError(f"{where}: every action needs an app")
        if entry["name"] in kinds:
            raise ValueError(f"{where}: defined twice")
        kinds[entry["name"]] = Kind(
            name=entry["name"], describe=entry.get("describe", ""),
            fields=tuple(entry.get("fields", ["title"])), actions=tuple(actions),
            title=entry.get("title", "{title}"), confirm=entry.get("confirm"),
        )
    kinds.setdefault(TODO.name, TODO)
    if apps is not None:
        for kind in kinds.values():
            missing = sorted({a["app"] for a in kind.actions} - apps)
            if missing:
                raise ValueError(f"kind {kind.name!r}: no such app: {', '.join(missing)}"
                                 f" (connected: {', '.join(sorted(apps)) or 'none'})")
    return kinds
