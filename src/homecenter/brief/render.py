"""Two renderings of a Brief: plain markdown, and styled Craft blocks.

The Craft rendering is where the brief earns its place in Craft: a themed
card page, a centred summary line, the focus picks as coloured callouts,
projects as coloured tags, overdue notes highlighted, links as preview cards.
"""

from __future__ import annotations

from typing import Any
from zlib import crc32

from ..model import Brief, Item, Section

_WEEKDAYS = "一二三四五六日"

# (light, dark) pastel pairs; a project always gets the same one.
_TAG_COLORS = [
    ("#DCEBFF", "#1F3A5F"), ("#DDF5E4", "#1F4A2E"), ("#FFE9D6", "#5A3518"),
    ("#EFE3FF", "#3D2A5C"), ("#FFE0EA", "#5C2439"), ("#FFF4C7", "#524411"),
    ("#D9F3F4", "#1B4648"), ("#E9ECEF", "#3A3F45"),
]
_URGENT = ("#FFD9D6", "#5C221D")
_FOCUS = ("#F59E0B", "#FFB133")
_ERROR = ("#E5484D", "#FF6369")


# ---------------------------------------------------------------- markdown


def _heading(section: Section) -> str:
    return f"{section.icon} {section.title}".strip()


def _md_line(item: Item, index: int | None) -> str:
    label = f"[{item.title}]({item.url})" if item.url else item.title
    if item.tag:
        label += f" · {item.tag}"
    if item.note:
        label += f"（{item.note}）"
    if index is not None:
        return f"{index}. {label}"
    return f"- [{'x' if item.done else ' '}] {label}" if item.checkable else f"- {label}"


def render_markdown(brief: Brief) -> str:
    parts = []
    for section in (s for s in brief.sections if not s.is_empty):
        block = [f"## {_heading(section)}"]
        if section.error:
            block.append(f"⚠️ 这一节没取到：{section.error}")
        if section.text:
            block.append(section.text)
        if section.items:
            if section.layout == "digest":
                block.append("\n".join(
                    f"- **{i.title}**" + (f" · {i.tag}" if i.tag else "") + (f"\n  {i.note}" if i.note else "")
                    for i in section.items))
            else:
                numbered = section.layout == "focus"
                block.append("\n".join(_md_line(i, n if numbered else None) for n, i in enumerate(section.items, 1)))
        parts.append("\n\n".join(block))
    return "\n\n".join(parts) or "今天没有要列的内容。"


# ------------------------------------------------------------------- craft


def summary_line(brief: Brief) -> str:
    """'12月16日 周三 · 今天 2 · 遗留 1'"""
    day = brief.day
    parts = [f"{day.month}月{day.day}日 周{_WEEKDAYS[day.weekday()]}"]
    parts += [
        f"{s.title} {len(s.items)}"
        for s in brief.sections
        if s.layout == "list" and any(i.checkable for i in s.items)
    ]
    return " · ".join(parts)


def _highlight(text: str, colors: tuple[str, str]) -> str:
    return f'<highlight color="{colors[0]}" colorDark="{colors[1]}"> {text} </highlight>'


def _tag(text: str) -> str:
    return _highlight(text, _TAG_COLORS[crc32(text.encode()) % len(_TAG_COLORS)])


def _label(item: Item, *, bold: bool = False) -> str:
    title = item.title.replace("[", "\\[").replace("]", "\\]")
    if bold:
        title = f"**{title}**"
    label = f"[{title}]({item.url})" if item.url else title
    if item.tag:
        label += " " + _tag(item.tag)
    return label


def _note(item: Item) -> str:
    if not item.note:
        return ""
    return " " + _highlight(item.note, _URGENT) if item.urgent else f" · {item.note}"


def _callout(markdown: str, colors: tuple[str, str], **extra: Any) -> dict:
    return {"type": "text", "markdown": markdown, "decorations": ["callout"],
            "color": colors[0], "colorDark": colors[1], **extra}


def _section_blocks(section: Section) -> list[dict]:
    blocks: list[dict] = [{"type": "text", "textStyle": "h2", "markdown": _heading(section)}]
    if section.error:
        blocks.append(_callout(f"⚠️ 这一节没取到：{section.error}", _ERROR))
    if section.text:
        blocks.append({"type": "text", "markdown": section.text})
    for n, item in enumerate(section.items, 1):
        if section.layout == "focus":
            blocks.append(_callout(f"**{n}.** {_label(item, bold=True)}", _FOCUS))
            if item.note:
                blocks.append(_callout(item.note, _FOCUS, textStyle="caption"))
        elif section.layout == "cards" and item.url:
            blocks.append({"type": "richUrl", "url": item.url})
        elif section.layout == "digest":
            blocks.append({"type": "text", "markdown": _label(item, bold=True)})
            if item.note:
                blocks.append({"type": "text", "markdown": item.note, "indentationLevel": 1})
        elif item.checkable:
            blocks.append({
                "type": "text", "listStyle": "task",
                "taskInfo": {"state": "done" if item.done else "todo"},
                "markdown": _label(item) + _note(item),
            })
        else:
            blocks.append({"type": "text", "listStyle": "bullet", "markdown": _label(item) + _note(item)})
    return blocks


def render_craft_blocks(brief: Brief) -> list[dict]:
    """The page content as Craft block JSON."""
    blocks: list[dict] = [
        {"type": "text", "textStyle": "caption", "textAlignment": "center", "markdown": summary_line(brief)}
    ]
    sections = [s for s in brief.sections if not s.is_empty]
    if not sections:
        blocks.append({"type": "text", "textAlignment": "center", "markdown": "今天没有要列的内容。"})
    for index, section in enumerate(sections):
        if index:
            blocks.append({"type": "line", "lineStyle": "light"})
        blocks.extend(_section_blocks(section))
    return blocks
