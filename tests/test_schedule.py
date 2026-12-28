"""When the heartbeat runs and when the brief is published (PRD「成本控制」, decided 2026-12-27)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from homecenter.schedule import brief_due, next_interval

TZ = ZoneInfo("America/Vancouver")


def at(h, m=0, d=28):
    return datetime(2026, 12, d, h, m, tzinfo=TZ)


def test_quiet_beats_double_from_one_minute_up_to_fifteen_in_the_day():
    interval, seen = None, []
    for _ in range(7):
        interval = next_interval(interval, active=False, now=at(10))
        seen.append(interval / 60)
    assert seen == [1, 2, 4, 8, 15, 15, 15]


def test_at_night_quiet_beats_may_slow_to_an_hour():
    interval = 15 * 60
    seen = []
    for _ in range(4):
        interval = next_interval(interval, active=False, now=at(2))
        seen.append(interval / 60)
    assert seen == [30, 60, 60, 60]


def test_morning_brings_a_night_interval_back_under_the_day_cap():
    assert next_interval(60 * 60, active=False, now=at(7, 5)) == 15 * 60


def test_any_activity_goes_back_to_one_minute():
    assert next_interval(15 * 60, active=True, now=at(10)) == 60
    assert next_interval(60 * 60, active=True, now=at(2)) == 60


def test_the_brief_is_due_from_seven_once_a_day():
    assert not brief_due(at(6, 59), published_today=False)
    assert brief_due(at(7, 0), published_today=False)
    assert brief_due(at(13, 30), published_today=False)  # the computer slept through 7:00: catch up
    assert not brief_due(at(7, 1), published_today=True)


class _Stop(Exception):
    pass


async def test_the_run_loop_publishes_once_from_seven_and_paces_the_heartbeat(monkeypatch):
    from homecenter import cli

    clock = [at(6, 58)]
    published, beats, waits = set(), [], []
    activity = iter([False, False, True, False])  # the third beat passes on a change

    async def fake_brief(cfg, day, dry_run, strict=False):
        assert not dry_run and strict
        published.add(day)

    async def fake_beat(cfg, day):
        beats.append(clock[0].strftime("%H:%M"))
        return next(activity)

    async def fake_sleep(seconds):
        waits.append(seconds / 60)
        if len(waits) == 4:
            raise _Stop
        clock[0] += timedelta(seconds=seconds)

    monkeypatch.setattr(cli, "_brief", fake_brief)
    monkeypatch.setattr(cli, "_beat", fake_beat)
    monkeypatch.setattr(cli, "_published_today", lambda cfg, day: day in published)

    class Cfg:
        timezone = TZ

    try:
        await cli._run(Cfg(), now=lambda: clock[0], sleep=fake_sleep)
    except _Stop:
        pass
    assert beats == ["06:58", "06:59", "07:01", "07:02"]
    assert published == {date(2026, 12, 28)}  # once, at the first beat from 7:00
    # 6:58 quiet -> 1; 6:59 quiet -> 2; 7:01 brief + change -> 1; 7:02 quiet -> 2
    assert waits == [1, 2, 1, 2]


async def test_a_failing_brief_does_not_stop_the_heartbeat(monkeypatch, capsys):
    from homecenter import cli

    beats = []

    async def broken_brief(cfg, day, dry_run, strict=False):
        raise RuntimeError("Craft is down")

    async def fake_beat(cfg, day):
        beats.append(day)
        return False

    async def stop(seconds):
        raise _Stop

    monkeypatch.setattr(cli, "_brief", broken_brief)
    monkeypatch.setattr(cli, "_beat", fake_beat)
    monkeypatch.setattr(cli, "_published_today", lambda cfg, day: False)

    class Cfg:
        timezone = TZ

    try:
        await cli._run(Cfg(), now=lambda: at(8), sleep=stop)
    except _Stop:
        pass
    assert beats == [date(2026, 12, 28)]
    assert "Craft is down" in capsys.readouterr().out


async def test_a_scheduled_brief_waits_while_a_server_is_unreachable(monkeypatch, tmp_path):
    # A laptop in "dark wake" may reach Craft but not OmniFocus: publishing then would put
    # a brief without tasks in the daily note and mark the day as done.
    from contextlib import asynccontextmanager

    from homecenter import cli
    from homecenter.ledger import Ledger

    published = []

    @asynccontextmanager
    async def fake_runtime(cfg, in_memory=False):
        yield cli.Runtime(cfg, {}, Ledger(":memory:"), None, unavailable={"omnifocus": "连不上 omnifocus：ReadError"})

    async def fake_run_brief(rt):
        published.append(rt.day)

    monkeypatch.setattr(cli, "runtime", fake_runtime)
    monkeypatch.setattr(cli, "run_brief", fake_run_brief)
    monkeypatch.setattr(cli, "heartbeat", lambda *a, **k: _noop())
    monkeypatch.setattr(cli, "build_sections", lambda raw: [])
    monkeypatch.setattr(cli.destinations, "build", lambda raw, where: object())

    class Cfg:
        timezone, sections, destination, sync_priority, brief_title = TZ, [], {}, [], "简报"

    import pytest

    with pytest.raises(cli.BriefPostponed, match="omnifocus"):
        await cli._brief(Cfg(), date(2026, 12, 28), False, strict=True)
    assert published == []
    await cli._brief(Cfg(), date(2026, 12, 28), False)  # by hand: publish what can be reached
    assert published == [date(2026, 12, 28)]


async def _noop():
    class Beat:
        def summary(self):
            return "没有变化。"
    return Beat()
