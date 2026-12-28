"""Dispatch and sync, exercised with made-up apps: the core knows nothing about real ones."""

from dataclasses import replace
from datetime import date

import pytest

from homecenter.apps.base import DONE, GONE, OPEN, Link
from homecenter.apps.omnifocus import OmniFocus, parse_tasks
from homecenter.dispatch import Dispatcher
from homecenter.kinds import load_kinds
from homecenter.ledger import Ledger
from homecenter.sync import heartbeat

DAY = date(2026, 12, 17)


class FakeApp:
    """An app that keeps its items in a dict and can be made to fail."""

    def __init__(self, name):
        self.name = name
        self.items: dict[str, dict] = {}
        self.state: dict[str, str] = {}
        self.down = False  # unreachable
        self.read_only = False  # reads work, writes fail
        self.calls: list[str] = []

    async def create(self, payload):
        self.calls.append("create")
        if self.down:
            raise RuntimeError(f"{self.name} is down")
        ref = f"{self.name}-{len(self.items) + 1}"
        self.items[ref], self.state[ref] = payload, OPEN
        return Link(0, self.name, ref, OPEN)

    async def states(self, links):
        self.calls.append("states")
        if self.down:
            raise RuntimeError(f"{self.name} is down")
        return {l.ref: self.state[l.ref] for l in links if l.ref in self.state}

    async def set_state(self, changes):
        self.calls.append("set_state")
        if self.down or self.read_only:
            return {l.ref for l, _ in changes}
        for link, state in changes:
            self.state[link.ref] = state
        return set()


BILL = {"name": "bill", "describe": "账单", "fields": ["payee", "amount", "due"], "title": "付{payee}",
        "actions": [{"app": "tasks", "title": "付{payee}", "due": "{due}", "note": "{amount} {source}"},
                    {"app": "money", "payee": "{payee}", "amount": "{amount}", "memo": "{missing}"}]}
TODO = {"name": "todo", "actions": [{"app": "tasks", "title": "{title}"}]}


class FakeLlm:
    def __init__(self, kind, fields):
        self.answer, self.asked = (kind, fields), []

    async def recognise(self, text, kinds, today):
        self.asked.append((text, [k.name for k in kinds], today))
        return self.answer


@pytest.fixture
def world():
    apps = {"tasks": FakeApp("tasks"), "money": FakeApp("money"), "page": FakeApp("page")}
    return apps, Ledger(":memory:")


def _dispatcher(world, llm=None, answers=None):
    apps, ledger = world
    asked = []

    async def confirm(plan):
        asked.append(plan.describe())
        return answers.pop(0) if answers else True

    dispatcher = Dispatcher(load_kinds([BILL, TODO], set(apps)), apps, ledger, llm, confirm)
    return dispatcher, asked


# ------------------------------------------------------------------ dispatch


async def test_one_bill_goes_to_two_apps_after_one_confirmation_and_is_linked(world):
    apps, ledger = world
    llm = FakeLlm("bill", {"payee": "电费", "amount": "86", "due": "2026-12-28", "extra": "ignored"})
    dispatcher, asked = _dispatcher(world, llm)
    plan, outcome = await dispatcher.handle("BC Hydro 账单 86 元 28 号前", today=DAY, source="gmail:m1")
    assert llm.asked == [("BC Hydro 账单 86 元 28 号前", ["bill", "todo"], DAY)]
    assert asked == ["付电费  [bill]\n  → tasks: title=付电费，due=2026-12-28，note=86 gmail:m1\n"
                     "  → money: payee=电费，amount=86"]  # the empty memo is left unset
    assert apps["tasks"].items == {"tasks-1": {"title": "付电费", "due": "2026-12-28", "note": "86 gmail:m1"}}
    assert apps["money"].items == {"money-1": {"payee": "电费", "amount": "86"}}
    assert outcome.created == {"tasks": "tasks-1", "money": "money-1"}
    assert [(l.app, l.ref, l.state) for l in ledger.links_of(outcome.thing_id)] == [
        ("money", "money-1", OPEN), ("tasks", "tasks-1", OPEN)]


async def test_the_same_source_is_only_handled_once(world):
    dispatcher, _ = _dispatcher(world, FakeLlm("todo", {"title": "回邮件"}))
    assert await dispatcher.handle("x", today=DAY, source="slack:1") is not None
    assert await dispatcher.handle("x again", today=DAY, source="slack:1") is None
    assert len(world[0]["tasks"].items) == 1


async def test_a_plain_todo_needs_no_model_and_no_confirmation(world):
    dispatcher, asked = _dispatcher(world)
    plan, outcome = await dispatcher.handle("买牛奶", today=DAY)
    assert (plan.kind.name, asked, world[0]["tasks"].items) == ("todo", [], {"tasks-1": {"title": "买牛奶"}})
    assert outcome.created == {"tasks": "tasks-1"}


async def test_saying_no_creates_nothing(world):
    dispatcher, _ = _dispatcher(world, FakeLlm("bill", {"payee": "水费"}), answers=[False])
    plan, outcome = await dispatcher.handle("水费账单", today=DAY)
    assert outcome is None and not world[0]["tasks"].items and not world[0]["money"].items


async def test_an_unrecognised_kind_falls_back_to_a_todo(world):
    dispatcher, _ = _dispatcher(world, FakeLlm("recipe", {"title": "试试这个菜谱"}))
    plan, _ = await dispatcher.handle("看到一个菜谱", today=DAY)
    assert plan.kind.name == "todo" and world[0]["tasks"].items["tasks-1"] == {"title": "试试这个菜谱"}


async def test_one_app_failing_does_not_stop_the_other_and_is_retried_later(world):
    apps, ledger = world
    apps["money"].down = True
    dispatcher, _ = _dispatcher(world, FakeLlm("bill", {"payee": "电费", "amount": "86"}))
    _, outcome = await dispatcher.handle("电费", today=DAY)
    assert outcome.created == {"tasks": "tasks-1"} and outcome.failed == {"money": "money is down"}
    assert await dispatcher.retry_pending() == 0  # still down: stays queued
    apps["money"].down = False
    assert await dispatcher.retry_pending() == 1
    assert apps["money"].items == {"money-1": {"payee": "电费", "amount": "86"}}
    assert {l.app for l in ledger.links_of(outcome.thing_id)} == {"tasks", "money"}
    assert await dispatcher.retry_pending() == 0  # and is not created twice


@pytest.mark.parametrize("raw, message", [
    ([{"name": "x", "actions": [{"app": "nowhere", "title": "{title}"}]}], "kind 'x': no such app: nowhere"),
    ([{"name": "x"}], "needs at least one action"),
    ([{"name": "x", "actions": [{"title": "t"}]}], "every action needs an app"),
    ([{"name": "x", "action": []}], "unknown option action"),
    ([TODO, TODO], "defined twice"),
])
def test_kind_mistakes_are_refused_with_the_reason(raw, message):
    with pytest.raises(ValueError, match=message):
        load_kinds(raw, {"tasks", "money"})


def test_without_any_kinds_a_todo_goes_to_omnifocus():
    kinds = load_kinds([], {"omnifocus"})
    title, actions = kinds["todo"].render({"title": "买牛奶", "source": ""})
    assert (title, actions[0].app, actions[0].payload) == ("买牛奶", "omnifocus", {"title": "买牛奶"})


# ---------------------------------------------------------------------- sync


def _linked(world, *names, until=None):
    """One thing with an open copy in each named app."""
    apps, ledger = world
    thing = ledger.new_thing("todo", "付电费")
    for name in names:
        ref = f"{name}-1"
        apps[name].state[ref] = OPEN
        ledger.link(Link(thing, name, ref), sync_until=until)
    return thing


async def _beat(world, day=DAY):
    apps, ledger = world
    return await heartbeat(ledger, apps, day, priority=["tasks"])


async def test_ticking_in_either_app_ticks_the_other(world):
    apps, ledger = world
    thing = _linked(world, "tasks", "page")
    apps["tasks"].state["tasks-1"] = DONE
    beat = await _beat(world)
    assert apps["page"].state["page-1"] == DONE
    assert beat.summary() == "付电费: done（tasks → page）"
    apps["page"].state["page-1"] = OPEN  # un-ticked on the page
    await _beat(world)
    assert apps["tasks"].state["tasks-1"] == OPEN
    assert [l.state for l in ledger.links_of(thing)] == [OPEN, OPEN]


async def test_a_quiet_beat_reads_each_app_once_and_writes_nothing(world):
    apps, _ = world
    _linked(world, "tasks", "page")
    beat = await _beat(world)
    assert beat.summary() == "没有变化。"
    assert apps["tasks"].calls == ["states"] and apps["page"].calls == ["states"]


async def test_when_both_changed_differently_the_trusted_app_wins(world):
    apps, ledger = world
    thing = ledger.new_thing("todo", "t")
    apps["tasks"].state["tasks-1"], apps["page"].state["page-1"] = OPEN, DONE
    ledger.link(Link(thing, "tasks", "tasks-1", DONE))  # last synced as done; since then
    ledger.link(Link(thing, "page", "page-1", OPEN))  # tasks re-opened it and page ticked it
    await _beat(world)
    assert (apps["tasks"].state["tasks-1"], apps["page"].state["page-1"]) == (OPEN, OPEN)


async def test_a_failed_write_is_not_recorded_and_is_passed_on_next_beat(world):
    apps, ledger = world
    thing = _linked(world, "tasks", "page")
    apps["page"].state["page-1"] = DONE
    apps["tasks"].read_only = True
    beat = await _beat(world)
    assert beat.failed == [("付电费", "tasks")] and apps["tasks"].state["tasks-1"] == OPEN
    assert [l.state for l in ledger.links_of(thing)] == [OPEN, OPEN]  # nothing recorded yet
    # The trusted app still says open, but the tick on the page must not be undone:
    apps["tasks"].read_only = False
    await _beat(world)
    assert apps["tasks"].state["tasks-1"] == DONE and apps["page"].state["page-1"] == DONE
    assert [l.state for l in ledger.links_of(thing)] == [DONE, DONE]


async def test_an_unreachable_app_is_skipped_and_caught_up_later(world):
    apps, _ = world
    _linked(world, "tasks", "page")
    apps["tasks"].state["tasks-1"] = DONE
    apps["page"].down = True
    beat = await _beat(world)
    assert beat.unreachable == ["page"] and not beat.changes
    apps["page"].down = False
    await _beat(world)
    assert apps["page"].state["page-1"] == DONE


async def test_three_copies_all_follow_one_change(world):
    apps, _ = world
    _linked(world, "tasks", "page", "money")
    apps["money"].state["money-1"] = DONE
    beat = await _beat(world)
    assert apps["tasks"].state["tasks-1"] == DONE and apps["page"].state["page-1"] == DONE
    assert beat.changes == [("付电费", DONE, "money", ["page", "tasks"])]


async def test_a_copy_that_disappears_is_never_passed_on_as_a_deletion(world):
    apps, ledger = world
    _linked(world, "tasks", "page", "money")
    apps["page"].state["page-1"] = GONE
    apps["money"].state["money-1"] = DONE
    beat = await _beat(world)
    assert beat.gone == [("付电费", "page")]
    assert apps["tasks"].state["tasks-1"] == DONE  # the other two still sync
    apps["page"].calls.clear()
    await _beat(world)
    assert apps["page"].calls == []  # and the vanished copy is not looked at again


async def test_a_copy_whose_state_is_unknown_is_left_alone(world):
    apps, _ = world
    _linked(world, "tasks", "page")
    del apps["tasks"].state["tasks-1"]  # the app cannot say what happened to it
    apps["page"].state["page-1"] = DONE
    beat = await _beat(world)
    assert beat.summary() == "没有变化。" and "set_state" not in apps["tasks"].calls


async def test_copies_past_their_sync_date_are_out_of_scope(world):
    apps, _ = world
    thing = _linked(world, "tasks")
    apps["page"].state["page-1"] = OPEN
    world[1].link(Link(thing, "page", "page-1"), sync_until=DAY)
    apps["tasks"].state["tasks-1"] = DONE
    await _beat(world, day=date(2026, 12, 18))  # yesterday's brief page
    assert apps["page"].state["page-1"] == OPEN and apps["page"].calls == []
    await _beat(world, day=DAY)
    assert apps["page"].state["page-1"] == DONE


# ------------------------------------------------------- the OmniFocus adapter


class FakeServer:
    """Answers like the OmniFocus MCP server does, in its line format."""

    def __init__(self):
        self.calls = []
        self.open = "• 写周报 [aaaaaaaaaa1] (工作) #available\n• 收件箱里的事 [aaaaaaaaaa2] #next\n"
        self.closed = "• 付水费 [aaaaaaaaaa3] (家务) #completed\n• 不做了 [aaaaaaaaaa4] (家务) #dropped\n"

    async def call(self, tool, args):
        self.calls.append((tool, args))
        if tool == "query_omnifocus":
            return self.closed if args.get("includeCompleted") else self.open
        if tool == "add_omnifocus_task":
            return f'✅ Task "{args["name"]}" created successfully in your inbox (id: bbbbbbbbbb1).'
        if tool == "edit_item":
            return '✅ Task "x" updated successfully (id: aaaaaaaaaa1).'


def test_inbox_tasks_have_no_project_and_still_parse():
    task = parse_tasks("• 收件箱里的事 [aaaaaaaaaa2] #next")[0]
    assert (task.name, task.project, task.status) == ("收件箱里的事", "", "next")


async def test_omnifocus_adapter_creates_reads_and_writes_through_the_servers_tools():
    server = FakeServer()
    of = OmniFocus(server)
    link = await of.create({"title": "付电费", "due": "2026-12-28", "flagged": "true"})
    assert link.ref == "bbbbbbbbbb1"
    assert server.calls[-1] == ("add_omnifocus_task", {"name": "付电费", "dueDate": "2026-12-28", "flagged": True})
    with pytest.raises(ValueError, match="unknown keys: colour"):
        await of.create({"title": "x", "colour": "red"})

    links = [Link(1, "omnifocus", f"aaaaaaaaaa{n}") for n in (1, 3, 4, 9)]
    assert await of.states(links) == {"aaaaaaaaaa1": OPEN, "aaaaaaaaaa3": DONE, "aaaaaaaaaa4": GONE}
    server.calls.clear()
    assert await of.states(links[:1]) == {"aaaaaaaaaa1": OPEN}
    assert server.calls == []  # all open and already fetched: no request at all

    assert await of.set_state([(links[0], DONE), (links[1], OPEN)]) == set()
    assert [c[1]["newStatus"] for c in server.calls] == ["completed", "incomplete"]


# ------------------------------------------- the brief and the heartbeat together


class FakeCraft:
    """Keeps published pages; task blocks get ids and can be ticked like in the app."""

    name = "craft"

    def __init__(self):
        self.pages: dict[str, dict[str, list]] = {}  # page id -> block id -> [state, markdown]
        self.made = 0

    async def add_page(self, title, blocks, *, day, parent, style):
        self.made += 1
        page_id = f"page-{self.made}"
        self.pages[page_id] = {
            f"{page_id}-b{n}": [OPEN, b["markdown"]] for n, b in enumerate(blocks) if b.get("listStyle") == "task"}
        return page_id

    async def delete_block(self, block_id):
        self.pages.pop(block_id, None)

    async def page_tasks(self, page_id):
        return {ref: tuple(v) for ref, v in self.pages[page_id].items()}

    async def states(self, links):
        return {l.ref: self.pages[l.container][l.ref][0] if l.ref in self.pages.get(l.container, {}) else GONE
                for l in links}

    async def set_state(self, changes):
        for link, state in changes:
            self.pages[link.container][link.ref][0] = state
        return set()


async def test_a_task_ticked_on_the_brief_page_is_completed_in_omnifocus_and_back():
    from homecenter.brief.blocks import Context, destinations
    from homecenter.brief.pipeline import BriefRuntime, run_brief
    from homecenter.brief.sections import build_sections

    server, craft, ledger = FakeServer(), FakeCraft(), Ledger(":memory:")
    of = OmniFocus(server)
    sections = build_sections([{"title": "任务", "source": {"type": "omnifocus"}}])

    async def publish():
        ctx = Context(day=DAY, omnifocus=of, craft=craft, ledger=ledger)
        state = await run_brief(BriefRuntime(DAY, "简报", sections, ctx, destinations.build({"type": "craft"}, "d"), ledger))
        return state["ref"]

    page = await publish()
    blocks = {md.split("]")[0].lstrip("["): ref for ref, (_, md) in craft.pages[page].items()}
    assert set(blocks) == {"写周报", "收件箱里的事"}
    apps = {"omnifocus": of, "craft": craft}

    # ticked in Craft -> completed in OmniFocus
    craft.pages[page][blocks["写周报"]][0] = DONE
    server.calls.clear()
    beat = await heartbeat(ledger, apps, DAY, ["omnifocus"])
    assert ("edit_item", {"itemType": "task", "id": "aaaaaaaaaa1", "newStatus": "completed"}) in server.calls
    assert beat.summary() == "写周报: done（craft → omnifocus）"

    # completed in OmniFocus -> ticked in Craft
    server.open = "• 写周报 [aaaaaaaaaa1] (工作) #available\n"
    server.closed = "• 收件箱里的事 [aaaaaaaaaa2] #completed\n"
    of._open = None  # a new run starts with a fresh adapter
    # (写周报 is open again on the server only because this fake ignores edits; OmniFocus wins.)
    await heartbeat(ledger, apps, DAY, ["omnifocus"])
    assert craft.pages[page][blocks["收件箱里的事"]][0] == DONE
    assert craft.pages[page][blocks["写周报"]][0] == OPEN

    # publishing again the same day replaces the page and forgets the old blocks
    new_page = await publish()
    assert new_page != page and page not in craft.pages
    assert {l.container for links in ledger.links_to_sync(DAY).values() for l in links if l.app == "craft"} == {new_page}


# ---------------------------------------------------------------- runtime


async def test_servers_are_closed_in_reverse_order_of_opening(monkeypatch, tmp_path):
    # Each server's transport holds an anyio cancel scope; they nest, so closing
    # the first-opened one while a later one is still open raises at exit.
    from homecenter import cli
    from homecenter.config import Config, ServerConfig

    events = []

    class FakeServer:
        def __init__(self, name, *_args, **_kw):
            self.name = name

        async def connect(self, **_kw):
            events.append(("open", self.name))

        async def aclose(self):
            events.append(("close", self.name))

    monkeypatch.setattr(cli, "McpServer", FakeServer)
    monkeypatch.setattr(cli, "ADAPTERS", {})
    from zoneinfo import ZoneInfo

    cfg = Config(ZoneInfo("UTC"), tmp_path, {"a": ServerConfig(url="x"), "b": ServerConfig(url="y")}, "t", {}, [])
    async with cli.runtime(cfg, in_memory=True):
        pass
    assert events == [("open", "a"), ("open", "b"), ("close", "b"), ("close", "a")]


# ------------------------------------------------------- repeating tasks


def test_attributes_after_the_status_still_parse_and_mark_repeating_tasks():
    # Asking for repetitionRule makes the server append it after the status.
    task = parse_tasks("• 测试：虚构的仙人掌 [aaaaaaaaaa5] [due: 2026-12-27] #overdue [rule: FREQ=DAILY]")[0]
    assert (task.id, task.status, task.due, task.repeats) == ("aaaaaaaaaa5", "overdue", date(2026, 12, 27), True)
    assert parse_tasks("• 写周报 [aaaaaaaaaa1] (工作) #available")[0].repeats is False


async def test_completing_a_repeating_task_is_refused_without_asking_the_server():
    server = FakeServer()
    server.open = "• 测试：虚构的仙人掌 [aaaaaaaaaa5] [due: 2026-12-27] #overdue [rule: FREQ=DAILY]\n"
    of = OmniFocus(server)
    link = Link(1, "omnifocus", "aaaaaaaaaa5")
    await of.states([link])
    assert await of.set_state([(link, DONE)]) == {"aaaaaaaaaa5"}
    assert "aaaaaaaaaa5" in of.refused
    assert not [c for c in server.calls if c[0] == "edit_item"]


class RefusingApp(FakeApp):
    """Like OmniFocus with a repeating task: never accepts DONE for these refs."""

    def __init__(self, name, refuse):
        super().__init__(name)
        self.refuse = set(refuse)
        self.refused: dict[str, str] = {}

    async def set_state(self, changes):
        self.refused = {l.ref: "重复任务要在 OmniFocus 里完成" for l, s in changes if l.ref in self.refuse and s == DONE}
        rest = [(l, s) for l, s in changes if l.ref not in self.refused]
        return set(self.refused) | await super().set_state(rest)


async def test_a_change_the_trusted_app_refuses_is_undone_where_it_was_made():
    ledger = Ledger(":memory:")
    tasks, page = RefusingApp("tasks", {"t1"}), FakeApp("page")
    tasks.state["t1"], page.state["p1"] = OPEN, OPEN
    thing = ledger.new_thing("todo", "测试：虚构的仙人掌")
    ledger.link(Link(thing, "tasks", "t1", OPEN))
    ledger.link(Link(thing, "page", "p1", OPEN))
    apps = {"tasks": tasks, "page": page}

    page.state["p1"] = DONE  # ticked on the brief page
    beat = await heartbeat(ledger, apps, DAY, ["tasks"])
    assert page.state["p1"] == OPEN and tasks.state["t1"] == OPEN
    assert beat.refused == [("测试：虚构的仙人掌", "tasks", "重复任务要在 OmniFocus 里完成")]
    assert not beat.failed
    assert "重复任务要在 OmniFocus 里完成" in beat.summary()

    page.calls.clear()
    quiet = await heartbeat(ledger, apps, DAY, ["tasks"])
    assert quiet.summary() == "没有变化。" and "set_state" not in page.calls


class RepeatingServer(FakeServer):
    """A daily task whose occurrence for DAY was finished in the app: the finished
    occurrence is listed as `<id>.0`, and the series id moved on to tomorrow."""

    def __init__(self, completed_on):
        super().__init__()
        self.open = "• 测试：虚构的仙人掌 [aaaaaaaaaa5] [due: 2026-12-18] #duesoon [rule: FREQ=DAILY]\n"
        self.closed = (f"• 测试：虚构的仙人掌 [aaaaaaaaaa5.0] [due: 2026-12-17] #completed [rule: FREQ=DAILY] "
                       f"[modified: {completed_on}] [completed: {completed_on}]\n")


async def test_a_repeating_task_finished_today_counts_as_done_for_today_only():
    link = Link(1, "omnifocus", "aaaaaaaaaa5")
    assert await OmniFocus(RepeatingServer("2026-12-17"), today=lambda: DAY).states([link]) == {link.ref: DONE}
    assert await OmniFocus(RepeatingServer("2026-12-16"), today=lambda: DAY).states([link]) == {link.ref: OPEN}


async def test_a_repeating_task_finished_today_cannot_be_reopened_from_elsewhere():
    server = RepeatingServer("2026-12-17")
    of = OmniFocus(server, today=lambda: DAY)
    link = Link(1, "omnifocus", "aaaaaaaaaa5", DONE)
    await of.states([link])
    assert await of.set_state([(link, OPEN)]) == {link.ref}
    assert link.ref in of.refused
    assert not [c for c in server.calls if c[0] == "edit_item"]


async def test_recognising_asks_for_little_thinking_and_leaves_room_for_it():
    # Haiku 5.5 thinks by default and its thinking counts toward max_tokens; a short
    # classification needs little of it, and a tight cap would cut the answer off.
    from homecenter.kinds import load_kinds
    from homecenter.llm import Llm, _Field, _Recognised

    sent = {}

    class FakeMessages:
        async def parse(self, **kwargs):
            sent.update(kwargs)

            class R:
                stop_reason = "end_turn"
                parsed_output = _Recognised(kind="todo", fields=[_Field(name="title", value="给虚构的盆栽换土")])
            return R()

    llm = Llm.__new__(Llm)
    llm._client, llm._model, llm._preferences = type("C", (), {"messages": FakeMessages()})(), "m", ""
    kinds = list(load_kinds([], {"omnifocus"}).values())
    assert await llm.recognise("给虚构的盆栽换土", kinds, DAY) == ("todo", {"title": "给虚构的盆栽换土"})
    assert sent["output_config"] == {"effort": "low"}
    assert sent["max_tokens"] >= 2000
