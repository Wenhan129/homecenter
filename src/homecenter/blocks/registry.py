"""Building blocks are classes registered under a type name and built from config.

A block's options are its constructor's keyword arguments, so a misspelt or
unknown option in the config is an error at start-up, not a silent no-op.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any, Generic, TypeVar

T = TypeVar("T")


@dataclass
class Context:
    """What blocks may use during one run. Built once and shared."""

    day: date
    omnifocus: Any = None  # connectors.omnifocus.OmniFocus
    craft: Any = None  # connectors.craft.Craft
    store: Any = None  # store.Store
    llm: Any = None  # llm.Llm, or None when no model is configured


@dataclass
class Registry(Generic[T]):
    kind: str  # "source", "step" or "destination", for error messages
    _types: dict[str, type] = field(default_factory=dict)

    def register(self, type_name: str):
        def decorate(cls):
            if type_name in self._types:
                raise ValueError(f"{self.kind} type registered twice: {type_name}")
            cls.type = type_name
            self._types[type_name] = cls
            return cls

        return decorate

    def types(self) -> dict[str, type]:
        return dict(self._types)

    def build(self, spec: dict[str, Any], where: str) -> T:
        """Build a block from a config table such as {type = "rss", feeds = [...]}."""
        options = dict(spec)
        type_name = options.pop("type", None)
        if type_name not in self._types:
            known = ", ".join(sorted(self._types))
            raise ValueError(f"{where}: unknown {self.kind} type {type_name!r}; known types: {known}")
        try:
            return self._types[type_name](**options)
        except TypeError as exc:
            # "Top.__init__() missing ... 'n'" -> "missing ... 'n'"
            reason = str(exc).split("() ", 1)[-1].replace("keyword argument", "option")
            raise ValueError(f"{where}: {self.kind} {type_name!r}: {reason}") from None
