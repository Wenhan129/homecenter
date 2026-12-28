"""Plain data types shared by the building blocks, the pipeline and the renderer."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date


@dataclass(frozen=True)
class Task:
    """One OmniFocus task, as much of it as the brief needs."""

    id: str
    name: str
    project: str = ""
    status: str = ""
    flagged: bool = False
    due: date | None = None
    planned: date | None = None
    defer: date | None = None
    repeats: bool = False
    completed: date | None = None

    @property
    def is_project_root(self) -> bool:
        # OmniFocus lists a project's root task with the project's own name.
        return bool(self.project) and self.name == self.project

    @property
    def url(self) -> str:
        return f"omnifocus:///task/{self.id}"


@dataclass(frozen=True)
class Item:
    """One line of a brief section.

    `key` identifies the underlying thing across sections and across days, so the
    pipeline can drop duplicates and tomorrow's brief can tell what carried over.
    Task items use "omnifocus:<task id>".
    """

    key: str
    title: str
    url: str | None = None
    note: str | None = None
    tag: str | None = None  # a short label shown beside the title, e.g. the project
    body: str | None = None  # longer text for a model to read; not shown
    urgent: bool = False  # the note deserves attention, e.g. overdue
    checkable: bool = False
    done: bool = False
    task: Task | None = None


@dataclass
class Section:
    """One titled part of the brief."""

    name: str
    title: str
    items: list[Item] = field(default_factory=list)
    icon: str = ""
    layout: str = "list"  # "list", "focus", "cards" (link previews) or "digest" (title plus summary)
    text: str | None = None
    error: str | None = None

    @property
    def is_empty(self) -> bool:
        return not self.items and not self.text and not self.error


@dataclass
class Brief:
    day: date
    title: str
    sections: list[Section] = field(default_factory=list)
