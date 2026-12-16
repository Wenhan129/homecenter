"""Turn a Brief into Craft-flavoured markdown. Kept short: it is read on a phone."""

from __future__ import annotations

from .model import Brief, Item, Section


def _line(item: Item, index: int | None) -> str:
    label = f"[{item.title}]({item.url})" if item.url else item.title
    if item.note:
        label += f"（{item.note}）"
    if item.checkable:
        return f"- [{'x' if item.done else ' '}] {label}"
    return f"{index}. {label}" if index is not None else f"- {label}"


def render_section(section: Section, *, numbered: bool = False) -> str:
    parts = [f"## {section.title}"]
    if section.error:
        parts.append(f"<callout>⚠️ 这一节没取到：{section.error}</callout>")
    if section.text:
        parts.append(section.text)
    if section.items:
        parts.append("\n".join(_line(i, n if numbered else None) for n, i in enumerate(section.items, 1)))
    return "\n\n".join(parts)


def render_brief(brief: Brief, numbered_slots: frozenset[str] = frozenset()) -> str:
    sections = [s for s in brief.sections if not s.is_empty]
    if not sections:
        return "今天没有要列的内容。"
    return "\n\n".join(render_section(s, numbered=s.slot in numbered_slots) for s in sections)
