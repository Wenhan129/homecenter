from datetime import date
from pathlib import Path

import pytest
import tomllib

from homecenter.config import load_config
from homecenter.apps.omnifocus import parse_tasks
from homecenter.model import Brief, Item, Section
from homecenter.brief.pipeline import BriefRuntime, run_brief
from homecenter.brief.render import render_craft_blocks, render_markdown, summary_line
from homecenter.brief.blocks import Context, destinations, sources, steps
import sys
from homecenter.brief.blocks.sources import parse_feed
from homecenter.brief.sections import build_sections

sources_module = sys.modules["homecenter.brief.blocks.sources"]  # the package attribute of that name is the registry
from homecenter.ledger import Ledger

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

    async def publish(self, brief, previous_ref, ctx):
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


EXAMPLE = tomllib.loads((Path(__file__).parent.parent / "config.example.toml").read_text(encoding="utf-8"))


def _sections(*names, extra=()):
    """Sections of the example config by name, so the tests exercise what ships."""
    raw = [s for s in EXAMPLE["brief"]["sections"] if s["name"] in names]
    return build_sections(raw + list(extra))


async def _run(sections, store=None, day=DAY, llm=None):
    sink = CaptureSink()
    ctx = Context(day=day, omnifocus=FakeOmniFocus(), ledger=store, llm=llm)
    state = await run_brief(BriefRuntime(day, "每日简报", sections, ctx, sink, store))
    return state, sink


def _ids(state, name):
    return [i.key.split(":")[1] for i in state["sections"][name].items]


async def test_each_task_appears_in_the_first_section_that_selects_it():
    state, _ = await _run(_sections("today", "carryover", "flagged", "next"))
    assert _ids(state, "today") == ["aaaaaaaaaa2", "aaaa-aaa_a6"]
    assert _ids(state, "carryover") == ["aaaaaaaaaa3"]  # overdue
    assert _ids(state, "flagged") == ["aaaaaaaaaa5"]  # 付水费 already under today
    # project root, deferred task and already-listed tasks are left out
    assert _ids(state, "next") == ["aaaaaaaaaa4"]


async def test_focus_gathers_from_the_sections_below_it_and_ranks_by_due_date():
    state, sink = await _run(_sections("focus", "today", "carryover", "flagged", "next"))
    assert _ids(state, "focus") == ["aaaaaaaaaa3", "aaaaaaaaaa2", "aaaaaaaaaa5"]
    markdown = sink.published[0][0]
    assert markdown.startswith("## 🎯 今天先做这三件\n\n1. [续签驾照](omnifocus:///task/aaaaaaaaaa3) · 家务（逾期 6 天）")
    assert "- [ ] [付水费](omnifocus:///task/aaaaaaaaaa2) · 家务（今天截止）" in markdown
    # gathering does not take the tasks away from their own sections
    assert _ids(state, "today") == ["aaaaaaaaaa2", "aaaa-aaa_a6"]


async def test_a_limit_counts_after_duplicates_are_removed():
    extra = [{"title": "标记", "source": {"type": "omnifocus"},
              "steps": [{"type": "filter", "flagged": True}, {"type": "top", "n": 1}]}]
    state, _ = await _run(_sections("today", extra=extra))
    assert _ids(state, "标记") == ["aaaaaaaaaa5"]  # not emptied by 付水费, which today already shows


async def test_yesterdays_unfinished_items_carry_over_and_rerun_replaces_the_page():
    store = Ledger(":memory:")
    sections = _sections("today", "carryover", "next")
    await _run(sections, store)
    _, sink = await _run(sections, store)  # same day again
    assert sink.published[0][1] == "page-1"
    state, _ = await _run(sections, store, day=date(2026, 12, 17))
    # 写周报 was planned for the 16th and is still open; 付水费 is now overdue.
    assert set(_ids(state, "carryover")) == {"aaaaaaaaaa2", "aaaaaaaaaa3", "aaaa-aaa_a6"}
    # Yesterday's "next" picks were listed too, but carryover does not follow that section.
    assert _ids(state, "next") == ["aaaaaaaaaa4", "aaaaaaaaaa5"]


async def test_carried_from_alone_follows_only_the_named_sections():
    store = Ledger(":memory:")
    spec = [{"title": "下一步", "name": "next", "source": {"type": "omnifocus"},
             "steps": [{"type": "filter", "status": ["next"], "started": True}]},
            {"title": "昨天的下一步", "source": {"type": "omnifocus"}, "exclusive": False,
             "steps": [{"type": "filter", "carried_from": ["next"]}]}]
    await _run(build_sections(spec[:1]), store)
    state, _ = await _run(build_sections(spec[::-1]), store, day=date(2026, 12, 17))
    assert _ids(state, "昨天的下一步") == ["aaaaaaaaaa4", "aaaaaaaaaa5"]


async def test_a_failing_section_costs_only_itself():
    @sources.register("test_boom")
    class Boom:
        async def fetch(self, ctx):
            raise RuntimeError("feed unreachable")

    extra = [{"title": "坏掉的", "source": {"type": "test_boom"}}]
    state, sink = await _run(_sections("today", extra=extra))
    assert state["sections"]["坏掉的"].error == "feed unreachable"
    assert "⚠️ 这一节没取到：feed unreachable" in sink.published[0][0]
    assert _ids(state, "today") == ["aaaaaaaaaa2", "aaaa-aaa_a6"]


async def test_a_new_app_is_one_source_class_and_existing_steps_work_on_it():
    @sources.register("test_books")
    class Books:
        """Made-up reading list."""

        def __init__(self, shelf: str):
            self.shelf = shelf

        async def fetch(self, ctx):
            return [Item(f"book:{n}", f"{self.shelf} {n}", tag=t) for n, t in [(2, "a"), (1, "b"), (3, "a")]]

    spec = [{"title": "在读", "source": {"type": "test_books", "shelf": "书"},
             "steps": [{"type": "filter", "tags": ["a"]}, {"type": "sort", "by": "title"}, {"type": "top", "n": 1}]},
            {"title": "备注", "text": "固定的一句话"}]
    _, sink = await _run(build_sections(spec))
    assert sink.published[0][0] == "## 在读\n\n- 书 2 · a\n\n## 备注\n\n固定的一句话"


@pytest.mark.parametrize("entry, message", [
    ({"title": "x", "source": {"type": "nope"}}, "unknown source type 'nope'.*omnifocus"),
    ({"title": "x", "source": {"type": "rss", "feed": "u"}}, "source 'rss'.*feed"),
    ({"title": "x", "source": {"type": "omnifocus"}, "steps": [{"type": "filter", "due": "soon"}]}, "due must be one of"),
    ({"title": "x", "source": {"type": "omnifocus"}, "steps": [{"type": "top"}]}, "step 'top'.*n"),
    ({"title": "x", "source": {"type": "omnifocus"}, "text": "t"}, "exactly one of source, from, text"),
    ({"title": "x"}, "exactly one of source, from, text"),
    ({"title": "x", "text": "t", "limit": 3}, "unknown option limit"),
    ({"title": "x", "from": ["ghost"]}, "unknown section 'ghost'"),
    ({"source": {"type": "omnifocus"}}, "needs a title"),
])
def test_config_mistakes_are_refused_with_the_reason(entry, message):
    with pytest.raises(ValueError, match=message):
        build_sections([entry])


def test_sections_cannot_share_a_name_or_gather_from_a_gathering_section():
    with pytest.raises(ValueError, match="share a name"):
        build_sections([{"title": "x", "text": "a"}, {"title": "x", "text": "b"}])
    with pytest.raises(ValueError, match="itself uses from"):
        build_sections([{"title": "a", "text": "t"}, {"title": "b", "from": ["a"]}, {"title": "c", "from": ["b"]}])


def test_markdown_skips_empty_sections_and_marks_done_items():
    brief = Brief(DAY, "t", [
        Section("a", "空的"),
        Section("b", "任务", items=[Item("k", "做完的", checkable=True, done=True)]),
    ])
    assert render_markdown(brief) == "## 任务\n\n- [x] 做完的"
    assert render_markdown(Brief(DAY, "t", [])) == "今天没有要列的内容。"


async def test_craft_rendering_uses_callouts_tags_tasks_and_cards():
    state, _ = await _run(_sections("focus", "today", "carryover", "flagged", "next"))
    brief = state["brief"]
    brief.sections.append(Section("news", "今天要读", layout="cards", items=[Item("rss:1", "A", url="https://x/a")]))
    assert summary_line(brief) == "12月16日 周三 · 今天 2 · 遗留 1 · 已标记 1 · 各项目下一步 1"
    blocks = render_craft_blocks(brief)
    assert blocks[0] == {"type": "text", "textStyle": "caption", "textAlignment": "center",
                         "markdown": "12月16日 周三 · 今天 2 · 遗留 1 · 已标记 1 · 各项目下一步 1"}
    first_pick = blocks[2]
    assert first_pick["decorations"] == ["callout"] and first_pick["color"] == "#F59E0B"
    assert first_pick["markdown"].startswith("**1.** [**续签驾照**](omnifocus:///task/aaaaaaaaaa3) <highlight")
    assert blocks[3]["textStyle"] == "caption" and blocks[3]["markdown"] == "逾期 6 天"
    tasks = [b for b in blocks if b.get("listStyle") == "task"]
    assert [t["taskInfo"] for t in tasks] == [{"state": "todo"}] * 5
    # the same project always gets the same tag colour; urgent notes are highlighted
    water, licence = tasks[0]["markdown"], tasks[2]["markdown"]
    tag = water[water.index("<highlight"): water.index("</highlight>")]
    assert "家务" in tag and tag in licence
    assert 'color="#FFD9D6"' in water and "今天截止" in water
    assert [b["type"] for b in blocks].count("line") == 5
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
    assert parse_feed(rss, "x") == [Item("rss:https://x/a", "A", url="https://x/a", tag="x")]
    assert parse_feed(atom) == [Item("rss:https://x/b", "B", url="https://x/b")]


def test_parse_feed_turns_html_descriptions_into_plain_text():
    rss = ("<rss><channel><item><title>A &amp; B</title><link>https://x/a</link>"
           "<description>&lt;p&gt;First   line.&lt;/p&gt;&lt;img src='x'/&gt; Second.</description>"
           "</item></channel></rss>")
    assert parse_feed(rss) == [Item("rss:https://x/a", "A & B", url="https://x/a", body="First line. Second.")]


FEEDS = {
    "https://x.com/feed": "<rss><channel>"
        "<item><title>Old story</title><link>https://x/old</link><description>seen before</description></item>"
        "<item><title>Model released</title><link>https://x/model</link><description>A lab released a model.</description></item>"
        "</channel></rss>",
    "https://y.ca/feed": "<rss><channel>"
        "<item><title>Transit strike</title><link>https://y/strike</link><description>Buses stop Monday.</description></item>"
        "<item><title>Celebrity news</title><link>https://y/celeb</link><description>Gossip.</description></item>"
        "</channel></rss>",
}
NEWS = {"title": "今日要闻", "name": "news", "icon": "📰", "layout": "digest",
        "source": {"type": "rss", "feeds": list(FEEDS) + ["https://down.example/feed"]},
        "steps": [{"type": "unseen"},
                  {"type": "llm", "prompt": "只要本地新闻", "limit": 2, "rewrite": True},
                  {"type": "top", "n": 2}]}


class FakeLlm:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    async def select(self, items, prompt, limit, rewrite):
        self.calls.append(([(i.url, i.body) for i in items], prompt, limit, rewrite))
        if self.fail:
            raise RuntimeError("model down")
        return [(1, "公交罢工", "周一起公交停运。"), (0, "新模型发布", "某实验室发布了新模型。")]


async def _news(monkeypatch, llm):
    async def fake_get(url):
        return FEEDS[url]  # the third feed is unreachable: KeyError

    monkeypatch.setattr(sources_module, "http_get", fake_get)
    store = Ledger(":memory:")
    store.record_brief(Brief(date(2026, 12, 15), "t", [Section("d", "x", items=[Item("rss:https://x/old", "Old")])]), None)
    state, sink = await _run(build_sections([NEWS]), store, llm=llm)
    return state["sections"]["news"], sink.published[0][0], state["brief"]


async def test_a_news_section_is_just_a_source_and_steps(monkeypatch):
    llm = FakeLlm()
    section, markdown, brief = await _news(monkeypatch, llm)
    # the model sees only stories no earlier brief showed, with the user's own instruction
    assert llm.calls == [([("https://x/model", "A lab released a model."), ("https://y/strike", "Buses stop Monday."),
                           ("https://y/celeb", "Gossip.")], "只要本地新闻", 2, True)]
    assert [(i.title, i.url, i.note, i.tag) for i in section.items] == [
        ("公交罢工", "https://y/strike", "周一起公交停运。", "y.ca"),
        ("新模型发布", "https://x/model", "某实验室发布了新模型。", "x.com"),
    ]
    assert markdown == "## 📰 今日要闻\n\n- **公交罢工** · y.ca\n  周一起公交停运。\n- **新模型发布** · x.com\n  某实验室发布了新模型。"
    blocks = render_craft_blocks(brief)
    assert blocks[2]["markdown"].startswith("[**公交罢工**](https://y/strike) <highlight")
    assert blocks[3] == {"type": "text", "markdown": "周一起公交停运。", "indentationLevel": 1}


@pytest.mark.parametrize("llm", [None, FakeLlm(fail=True)])
async def test_without_a_working_model_the_llm_step_lets_items_through(monkeypatch, llm):
    section, _, _ = await _news(monkeypatch, llm)
    assert [i.title for i in section.items] == ["Model released", "Transit strike"]
    assert all(i.note is None for i in section.items)


async def test_the_llm_step_on_tasks_keeps_their_titles_and_adds_the_reason():
    class Picker:
        async def select(self, items, prompt, limit, rewrite):
            return [(1, "改写的标题", "明天就要交")]

    spec = [{"title": "先做", "source": {"type": "omnifocus"},
             "steps": [{"type": "filter", "due": "any"}, {"type": "sort"}, {"type": "llm", "prompt": "挑一件", "limit": 1}]}]
    state, _ = await _run(build_sections(spec), llm=Picker())
    assert [(i.title, i.note, i.checkable) for i in state["sections"]["先做"].items] == [("付水费", "明天就要交", True)]


async def test_all_feeds_failing_is_reported_in_the_section(monkeypatch):
    async def fake_get(url):
        raise RuntimeError("timeout")

    monkeypatch.setattr(sources_module, "http_get", fake_get)
    state, _ = await _run(build_sections([NEWS]))
    assert state["sections"]["news"].error.startswith("一个源都没取到（x.com: timeout")


def test_example_config_loads_with_secrets_from_the_environment(monkeypatch):
    monkeypatch.setenv("CRAFT_MCP_URL", "https://craft.example/links/secret/mcp")
    cfg = load_config(Path(__file__).parent.parent / "config.example.toml")
    assert cfg.servers["craft"].url.endswith("/secret/mcp")
    assert cfg.servers["omnifocus"].auth == "oauth"
    assert [s.name for s in build_sections(cfg.sections)] == ["focus", "today", "carryover", "flagged", "next"]
    assert type(destinations.build(cfg.destination, "brief.destination")).__name__ == "CraftPage"
    assert cfg.sync_priority == ["omnifocus"] and cfg.kinds == []
    with pytest.raises(ValueError, match="destination 'craft'.*colour"):
        destinations.build({"type": "craft", "colour": "red"}, "brief.destination")


def test_the_commented_examples_in_the_config_are_valid():
    text = (Path(__file__).parent.parent / "config.example.toml").read_text(encoding="utf-8")
    def uncommented(start, end=None):
        lines = text[text.index(start): text.index(end) if end else None].splitlines()
        code = [l if l.startswith("##") else l.removeprefix("# ").removeprefix("#") for l in lines]
        return tomllib.loads("\n".join(code))

    (spec,) = build_sections(uncommented("# [[brief.sections]]")["brief"]["sections"])
    assert [type(s).__name__ for s in spec.steps] == ["Unseen", "AskModel", "Top"]
    from homecenter.kinds import TODO, load_kinds

    kinds = load_kinds(uncommented("# [[kinds]]", "# ---------------------------------------------------------------- 同步")["kinds"])
    assert kinds["todo"] == TODO  # the commented example is exactly the built-in one
    assert [a["app"] for a in kinds["bill"].actions] == ["omnifocus", "ynab"]


def test_config_refuses_an_unset_secret(monkeypatch):
    monkeypatch.delenv("CRAFT_MCP_URL", raising=False)
    with pytest.raises(ValueError, match="CRAFT_MCP_URL"):
        load_config(Path(__file__).parent.parent / "config.example.toml")


def test_loading_only_some_servers_needs_only_their_secrets(monkeypatch):
    # Logging in to OmniFocus has nothing to do with the Craft link.
    monkeypatch.delenv("CRAFT_MCP_URL", raising=False)
    cfg = load_config(Path(__file__).parent.parent / "config.example.toml", servers=["omnifocus"])
    assert list(cfg.servers) == ["omnifocus"]
    with pytest.raises(ValueError, match=r"\[servers.nowhere\]"):
        load_config(Path(__file__).parent.parent / "config.example.toml", servers=["nowhere"])


def test_login_does_not_ask_for_other_servers_secrets(monkeypatch):
    from homecenter import cli

    monkeypatch.delenv("CRAFT_MCP_URL", raising=False)
    logged_in = []

    async def fake_login(cfg, name):
        logged_in.append((name, list(cfg.servers)))

    monkeypatch.setattr(cli, "_login", fake_login)
    cli.main(["--config", str(Path(__file__).parent.parent / "config.example.toml"), "login", "omnifocus"])
    assert logged_in == [("omnifocus", ["omnifocus"])]
