"""The few steps that need a model. Everything else in the brief is plain code."""

from __future__ import annotations

from datetime import date

import anthropic
from pydantic import BaseModel

from .model import Item

DEFAULT_MODEL = "claude-haiku-5-5"


class _Pick(BaseModel):
    number: int
    reason: str


class _Picks(BaseModel):
    picks: list[_Pick]


class _Story(BaseModel):
    number: int
    title: str
    summary: str


class _Stories(BaseModel):
    stories: list[_Story]


class Llm:
    def __init__(self, model: str = DEFAULT_MODEL, preferences: str = ""):
        self._client = anthropic.AsyncAnthropic()
        self._model = model
        self._preferences = preferences

    async def pick_focus(self, candidates: list[Item], day: date, count: int) -> list[tuple[Item, str]]:
        """Choose the `count` tasks to do first, each with a one-line reason."""
        listing = "\n".join(
            f"{n}. {item.title}"
            + (f" [{item.tag}]" if item.tag else "")
            + (f"（{item.note}）" if item.note else "")
            for n, item in enumerate(candidates, 1)
        )
        prompt = (
            f"今天是 {day.isoformat()}。下面是我今天可以做的任务。"
            f"请挑出最应该先做的 {count} 件，按先后顺序排列，每件用不超过 20 个字说明理由。"
            "优先考虑临近的截止日期和拖延代价高的事。只从列表里选，用编号指代。\n\n"
            + (f"我的偏好：{self._preferences}\n\n" if self._preferences else "")
            + listing
        )
        response = await self._client.messages.parse(
            model=self._model,
            max_tokens=2000,
            messages=[{"role": "user", "content": prompt}],
            output_format=_Picks,
        )
        if response.stop_reason == "refusal" or response.parsed_output is None:
            raise RuntimeError(f"model returned no ranking (stop_reason={response.stop_reason})")
        chosen: list[tuple[Item, str]] = []
        seen: set[int] = set()
        for pick in response.parsed_output.picks:
            if 1 <= pick.number <= len(candidates) and pick.number not in seen:
                seen.add(pick.number)
                chosen.append((candidates[pick.number - 1], pick.reason))
        return chosen[:count]

    async def digest(self, entries: list, instruction: str, limit: int) -> list[tuple[int, str, str]]:
        """Pick up to `limit` feed entries and write each up. Returns (entry index, title, summary)."""
        listing = "\n\n".join(
            f"{n}. [{e.source}] {e.title}\n{e.summary}" for n, e in enumerate(entries, 1)
        )
        prompt = (
            f"下面是今天从几个来源抓到的 {len(entries)} 条内容。请为我整理一份简报：\n"
            f"- 最多选 {limit} 条，按重要程度排序；同一件事多个来源都报道了只留一条。\n"
            "- 每条给一个中文标题和一段不超过 60 字的中文概括，只根据给出的内容写，不要补充别处的信息。\n"
            "- 用编号指代原条目。\n"
            + (f"\n我的要求：{instruction}\n" if instruction else "")
            + (f"我的偏好：{self._preferences}\n" if self._preferences else "")
            + "\n"
            + listing
        )
        response = await self._client.messages.parse(
            model=self._model,
            max_tokens=4000,
            messages=[{"role": "user", "content": prompt}],
            output_format=_Stories,
        )
        if response.stop_reason == "refusal" or response.parsed_output is None:
            raise RuntimeError(f"model returned no digest (stop_reason={response.stop_reason})")
        chosen: list[tuple[int, str, str]] = []
        seen: set[int] = set()
        for story in response.parsed_output.stories:
            if 1 <= story.number <= len(entries) and story.number not in seen:
                seen.add(story.number)
                chosen.append((story.number - 1, story.title.strip(), story.summary.strip()))
        return chosen[:limit]
