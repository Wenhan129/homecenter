"""The one model call the `llm` step makes. Everything else is plain code."""

from __future__ import annotations

import anthropic
from pydantic import BaseModel

from .model import Item

DEFAULT_MODEL = "claude-haiku-5-5"


class _Pick(BaseModel):
    number: int
    title: str
    note: str


class _Picks(BaseModel):
    picks: list[_Pick]


def listing(items: list[Item]) -> str:
    lines = []
    for n, item in enumerate(items, 1):
        line = f"{n}. {item.title}"
        if item.tag:
            line += f" [{item.tag}]"
        if item.note:
            line += f"（{item.note}）"
        if item.body:
            line += f"\n   {item.body}"
        lines.append(line)
    return "\n".join(lines)


class Llm:
    def __init__(self, model: str = DEFAULT_MODEL, preferences: str = ""):
        self._client = anthropic.AsyncAnthropic()
        self._model = model
        self._preferences = preferences

    async def select(self, items: list[Item], prompt: str, limit: int, rewrite: bool) -> list[tuple[int, str, str]]:
        """Apply the user's instruction to the items. Returns (item index, title, note), in order."""
        title_rule = (
            "title 写一个简短的中文标题。" if rewrite else "title 原样照抄条目的标题，不要改写。"
        )
        request = (
            f"下面有 {len(items)} 个条目。请按我的要求处理：\n{prompt}\n\n"
            f"规则：最多保留 {limit} 条，按你认为合适的先后顺序排列；用 number 指代原条目的编号；"
            f"{title_rule}note 写一句不超过 60 字的中文说明，只根据给出的内容写，不要补充别处的信息；"
            "内容重复的条目只留一条。\n"
            + (f"\n我的偏好：{self._preferences}\n" if self._preferences else "")
            + "\n"
            + listing(items)
        )
        response = await self._client.messages.parse(
            model=self._model,
            max_tokens=4000,
            messages=[{"role": "user", "content": request}],
            output_format=_Picks,
        )
        if response.stop_reason == "refusal" or response.parsed_output is None:
            raise RuntimeError(f"model returned nothing usable (stop_reason={response.stop_reason})")
        chosen: list[tuple[int, str, str]] = []
        seen: set[int] = set()
        for pick in response.parsed_output.picks:
            if 1 <= pick.number <= len(items) and pick.number not in seen:
                seen.add(pick.number)
                chosen.append((pick.number - 1, pick.title.strip(), pick.note.strip()))
        return chosen[:limit]
