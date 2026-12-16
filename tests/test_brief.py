from datetime import date
from pathlib import Path

import pytest

from homecenter.config import load_config
from homecenter.connectors.omnifocus import parse_tasks
from homecenter.model import Brief, Item, Section
from homecenter.pipeline import BriefRuntime, run_brief
from homecenter.render import render_craft_blocks, render_markdown, summary_line
from homecenter.slots import Slot, SlotContext, build_slot, register, slot_types
from homecenter.slots import feeds
from homecenter.slots.feeds import FeedEntry, parse_feed
from homecenter.store import Store

DAY = date(2026, 12, 16)

# The line format the OmniFocus MCP server returns (made-up tasks).
SAMPLE = """7 tasks:
• 家务 [aaaaaaaaaa1] (家务) #blocked
• 🚩 付水费 [aaaaaaaaaa2] (家务) [due: 2026-12-16] [defer: 2026-12-10] [planned: 2026-12-16] #available
• 续签驾照 [aaaaaaaaaa3] (家务) [due: 2026-12-10] #available
• [import/x] Review: fix: [ABC-123] thing (#42) [aaaaaaaaaa4] (Reviews) #next
• 🚩 订机票 [aaaaaaaaaa5] (旅行) [due: 2027-01-05] #next
• 写周报 [aaaa-aaa_a6] (工作) [planned: 2026-12-16] #available
• 以后再说 [aaaaaaaaaa7] (Inbox) [defer: 2027-03-01] #next
"""


class FakeOmniFocus:
    async def open_tasks(self):
        return parse_tasks(SAMPLE)


class CaptureSink:
    def __init__(self):
        self.published = []

    async def publish(self, brief, previous_ref):
        self.published.append((render_markdown(brief), previous_ref))
        return f"page-{len(self.published)}"


def test_parse_tasks_reads_names_with_brackets_and_all_fields():
    tasks = {t.id: t for t in parse_tasks(SAMPLE)}
    assert len(tasks) == 7
    water = tasks["aaaaaaaaaa2"]
    assert (water.name, water.project, water.flagged, water.status) == ("付水费", "家务", True, "available")
    assert (water.due, water.planned, water.defer) == (DAY, DAY, date(2026, 12, 10))
    review = tasks["aaaaaaaaaa4"]
    assert review.name == "[import/x] Review: fix: [ABC-123] thing (#42)"
    assert review.project == "Reviews" and review.status == "next"
    assert tasks["aaaaaaaaaa1"].is_project_root
    assert tasks["aaaa-aaa_a6"].planned == DAY


def _slots(*types, **options):
    return [build_slot(t, t, None, options.get(t, {})) for t in types]


async def _run(slots, store=None, day=DAY):
    sink = CaptureSink()
    ctx = SlotContext(day=day, omnifocus=FakeOmniFocus(), store=store)
    state = await run_brief(BriefRuntime(day, "每日简报", slots, ctx, sink, store))
    return state, sink


def _ids(state, slot):
    return [i.key.split(":")[1] for i in state["sections"][slot].items]


async def test_each_task_appears_in_the_first_slot_that_selects_it():
    slots = _slots("focus", "omnifocus_today", "omnifocus_carryover", "omnifocus_flagged", "omnifocus_next")
    state, _ = await _run(slots)
    assert _ids(state, "omnifocus_today") == ["aaaaaaaaaa2", "aaaa-aaa_a6"]
    assert _ids(state, "omnifocus_carryover") == ["aaaaaaaaaa3"]  # overdue
    assert _ids(state, "omnifocus_flagged") == ["aaaaaaaaaa5"]  # 付水费 already under today
    # project root, deferred task and already-listed tasks are left out
    assert _ids(state, "omnifocus_next") == ["aaaaaaaaaa4"]


async def test_focus_is_shown_first_and_ranks_by_due_date():
    slots = _slots("focus", "omnifocus_today", "omnifocus_carryover", "omnifocus_next")
    state, sink = await _run(slots)
    assert _ids(state, "focus") == ["aaaaaaaaaa3", "aaaaaaaaaa2", "aaaaaaaaaa5"]
    markdown = sink.published[0][0]
    assert markdown.startswith("## 🎯 今天先做这三件\n\n1. [续签驾照](omnifocus:///task/aaaaaaaaaa3) · 家务（逾期 6 天）")
    assert "- [ ] [付水费](omnifocus:///task/aaaaaaaaaa2) · 家务（今天截止）" in markdown


async def test_yesterdays_unfinished_items_carry_over_and_rerun_replaces_the_page():
    store = Store(":memory:")
    slots = _slots("omnifocus_today", "omnifocus_carryover")
    await _run(slots, store)
    _, sink = await _run(slots, store)  # same day again
    assert sink.published[0][1] == "page-1"
    state, _ = await _run(slots, store, day=date(2026, 12, 17))
    # 写周报 was planned for the 16th and is still open; 付水费 is now overdue
    assert set(_ids(state, "omnifocus_carryover")) == {"aaaaaaaaaa2", "aaaaaaaaaa3", "aaaa-aaa_a6"}


async def test_a_failing_slot_costs_only_its_own_section():
    @register("test_boom")
    class Boom(Slot):
        default_title = "坏掉的"

        async def collect(self, ctx):
            raise RuntimeError("feed unreachable")

    state, sink = await _run(_slots("test_boom", "omnifocus_today"))
    assert state["sections"]["test_boom"].error == "feed unreachable"
    assert "⚠️ 这一节没取到：feed unreachable" in sink.published[0][0]
    assert _ids(state, "omnifocus_today") == ["aaaaaaaaaa2", "aaaa-aaa_a6"]


async def test_a_new_slot_is_one_class_and_one_config_entry():
    @register("test_weather")
    class Weather(Slot):
        default_title = "天气"

        async def collect(self, ctx):
            return self.section(text=f"{self.options['city']}：晴")

    slot = build_slot("test_weather", "weather", None, {"city": "Vancouver"})
    state, sink = await _run([slot])
    assert sink.published[0][0] == "## 天气\n\nVancouver：晴"
    assert "test_weather" in slot_types()


def test_unknown_slot_type_names_the_known_ones():
    with pytest.raises(ValueError, match="unknown slot type 'nope'.*omnifocus_today"):
        build_slot("nope", "nope", None, {})


def test_markdown_skips_empty_sections_and_marks_done_items():
    brief = Brief(DAY, "t", [
        Section("a", "空的"),
        Section("b", "任务", items=[Item("k", "做完的", checkable=True, done=True)]),
    ])
    assert render_markdown(brief) == "## 任务\n\n- [x] 做完的"
    assert render_markdown(Brief(DAY, "t", [])) == "今天没有要列的内容。"


async def test_craft_rendering_uses_callouts_tags_tasks_and_cards():
    slots = _slots("focus", "omnifocus_today", "omnifocus_carryover")
    state, _ = await _run(slots)
    brief = state["brief"]
    brief.sections.append(Section("news", "今天要读", layout="cards", items=[Item("rss:1", "A", url="https://x/a")]))
    assert summary_line(brief) == "12月16日 周三 · 今天 2 · 遗留 1"
    blocks = render_craft_blocks(brief)
    assert blocks[0] == {"type": "text", "textStyle": "caption", "textAlignment": "center",
                         "markdown": "12月16日 周三 · 今天 2 · 遗留 1"}
    first_pick = blocks[2]
    assert first_pick["decorations"] == ["callout"] and first_pick["color"] == "#F59E0B"
    assert first_pick["markdown"].startswith("**1.** [**续签驾照**](omnifocus:///task/aaaaaaaaaa3) <highlight")
    assert blocks[3]["textStyle"] == "caption" and blocks[3]["markdown"] == "逾期 6 天"
    tasks = [b for b in blocks if b.get("listStyle") == "task"]
    assert [t["taskInfo"] for t in tasks] == [{"state": "todo"}] * 3
    # the same project always gets the same tag colour; urgent notes are highlighted
    water, licence = tasks[0]["markdown"], tasks[2]["markdown"]
    tag = water[water.index("<highlight"): water.index("</highlight>")]
    assert "家务" in tag and tag in licence
    assert 'color="#FFD9D6"' in water and "今天截止" in water
    assert [b["type"] for b in blocks].count("line") == 3
    assert blocks[-1] == {"type": "richUrl", "url": "https://x/a"}


def test_craft_rendering_escapes_brackets_in_task_names():
    brief = Brief(DAY, "t", [Section("s", "今天", items=[
        Item("k", "[import/x] Review [ABC-1]", url="omnifocus:///task/x", checkable=True)])])
    task = render_craft_blocks(brief)[-1]
    assert task["markdown"] == "[\\[import/x\\] Review \\[ABC-1\\]](omnifocus:///task/x)"


def test_parse_feed_handles_rss_and_atom():
    rss = "<rss><channel><item><title>A</title><link>https://x/a</link></item></channel></rss>"
    atom = ('<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>B</title>'
            '<link href="https://x/b"/></entry></feed>')
    assert parse_feed(rss, "x") == [FeedEntry("A", "https://x/a", "", "x")]
    assert parse_feed(atom) == [FeedEntry("B", "https://x/b")]


def test_parse_feed_turns_html_descriptions_into_plain_text():
    rss = ("<rss><channel><item><title>A &amp; B</title><link>https://x/a</link>"
           "<description>&lt;p&gt;First   line.&lt;/p&gt;&lt;img src='x'/&gt; Second.</description>"
           "</item></channel></rss>")
    assert parse_feed(rss) == [FeedEntry("A & B", "https://x/a", "First line. Second.")]


ENTRIES = [
    FeedEntry("Old story", "https://x/old", "seen before", "x.com"),
    FeedEntry("Model released", "https://x/model", "A lab released a model.", "x.com"),
    FeedEntry("Transit strike", "https://y/strike", "Buses stop Monday.", "y.ca"),
    FeedEntry("Celebrity news", "https://y/celeb", "Gossip.", "y.ca"),
]


class FakeLlm:
    def __init__(self):
        self.calls = []

    async def digest(self, entries, instruction, limit):
        self.calls.append(([e.link for e in entries], instruction, limit))
        return [(1, "公交罢工", "周一起公交停运。"), (0, "新模型发布", "某实验室发布了新模型。")]


async def _digest(monkeypatch, llm, **options):
    async def fake_fetch(urls, per_feed):
        return ENTRIES

    monkeypatch.setattr(feeds, "fetch_entries", fake_fetch)
    store = Store(":memory:")
    store.record_brief(Brief(date(2026, 12, 15), "t", [Section("d", "x", items=[Item("rss:https://x/old", "Old")])]), None)
    slot = build_slot("digest", "digest", None, {"feeds": ["https://x/feed"], **options})
    sink = CaptureSink()
    ctx = SlotContext(day=DAY, store=store, llm=llm)
    state = await run_brief(BriefRuntime(DAY, "t", [slot], ctx, sink, store))
    return state["sections"]["digest"], sink.published[0][0], state["brief"]


async def test_digest_sends_unseen_stories_and_the_users_prompt_to_the_model(monkeypatch):
    llm = FakeLlm()
    section, markdown, brief = await _digest(monkeypatch, llm, prompt="只要本地新闻", limit=2)
    assert llm.calls == [(["https://x/model", "https://y/strike", "https://y/celeb"], "只要本地新闻", 2)]
    assert [(i.title, i.url, i.note, i.tag) for i in section.items] == [
        ("公交罢工", "https://y/strike", "周一起公交停运。", "y.ca"),
        ("新模型发布", "https://x/model", "某实验室发布了新模型。", "x.com"),
    ]
    assert markdown == "## 📰 今日要闻\n\n- **公交罢工** · y.ca\n  周一起公交停运。\n- **新模型发布** · x.com\n  某实验室发布了新模型。"
    blocks = render_craft_blocks(brief)
    assert blocks[2]["markdown"].startswith("[**公交罢工**](https://y/strike) <highlight")
    assert blocks[3] == {"type": "text", "markdown": "周一起公交停运。", "indentationLevel": 1}


async def test_digest_without_a_model_lists_the_newest_unseen_headlines(monkeypatch):
    section, _, _ = await _digest(monkeypatch, None, limit=2)
    assert [i.title for i in section.items] == ["Model released", "Transit strike"]
    assert all(i.note is None for i in section.items)


def test_example_config_loads_with_secrets_from_the_environment(monkeypatch):
    monkeypatch.setenv("CRAFT_MCP_URL", "https://craft.example/links/secret/mcp")
    cfg = load_config(Path(__file__).parent.parent / "config.example.toml")
    assert cfg.servers["craft"].url.endswith("/secret/mcp")
    assert cfg.servers["omnifocus"].auth == "oauth"
    assert [s.type for s in cfg.slots][:2] == ["focus", "omnifocus_today"]
    assert cfg.slots[-1].options == {"limit": 6}
    for slot in cfg.slots:
        build_slot(slot.type, slot.name, slot.title, slot.options)


def test_config_refuses_an_unset_secret(monkeypatch):
    monkeypatch.delenv("CRAFT_MCP_URL", raising=False)
    with pytest.raises(ValueError, match="CRAFT_MCP_URL"):
        load_config(Path(__file__).parent.parent / "config.example.toml")
