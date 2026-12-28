"""The two places a model is used: recognising what came in, and the brief's `llm` step."""

from __future__ import annotations

from datetime import date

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


class _Field(BaseModel):
    name: str
    value: str


class _Recognised(BaseModel):
    kind: str
    fields: list[_Field]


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

    async def recognise(self, text: str, kinds: list, today: date) -> tuple[str, dict[str, str]]:
        """Decide which kind of thing `text` is and pull out that kind's fields."""
        catalogue = "\n".join(
            f"- {k.name}：{k.describe or k.name}。要提取的字段：{', '.join(k.fields)}" for k in kinds)
        request = (
            f"今天是 {today.isoformat()}。下面是我收到或记下的一段内容。请判断它属于哪个种类，"
            "并提取该种类列出的字段。\n\n种类：\n" + catalogue + "\n\n"
            "规则：kind 填种类的名字；拿不准就填 todo。fields 里只填上面列出的字段名；"
            "日期写成 YYYY-MM-DD，相对日期按今天换算；内容里没有的字段不要编，直接省略；"
            "title 写成一句简短的、以动词开头的话。\n\n内容：\n" + text
        )
        response = await self._client.messages.parse(
            model=self._model,
            # A short classification: little thinking, and room for what thinking there is
            # (it counts toward max_tokens; a tight cap cuts the answer off).
            max_tokens=2000,
            output_config={"effort": "low"},
            messages=[{"role": "user", "content": request}],
            output_format=_Recognised,
        )
        if response.stop_reason == "refusal" or response.parsed_output is None:
            raise RuntimeError(f"model returned nothing usable (stop_reason={response.stop_reason})")
        out = response.parsed_output
        return out.kind.strip(), {f.name: f.value.strip() for f in out.fields if f.value.strip()}
