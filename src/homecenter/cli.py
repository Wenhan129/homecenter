"""Command line.

    homecenter add "..."      dispatch one thing to the apps its kind names
    homecenter sync           one heartbeat: bring every copy of each thing into line
    homecenter brief          build and publish the daily brief
    homecenter run            keep running: heartbeat at a varying pace, the brief from 7:00
    homecenter login <server> one-time browser login to an OAuth MCP server
    homecenter blocks         list the building blocks a brief section can use
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from .apps.base import App
from .apps.craft import Craft
from .apps.omnifocus import OmniFocus
from .brief.blocks import Context, destinations, sources, steps
from .brief.pipeline import BriefRuntime, run_brief
from .brief.sections import build_sections
from .config import Config, load_config
from .dispatch import Dispatcher, Plan
from .kinds import load_kinds
from .ledger import Ledger
from .mcp_client import McpServer
from .schedule import brief_due, next_interval
from .sync import heartbeat

# server name in the config -> the adapter that speaks to it
ADAPTERS = {"omnifocus": OmniFocus, "craft": Craft}


@dataclass
class Runtime:
    cfg: Config
    apps: dict[str, App]
    ledger: Ledger
    llm: Any
    unavailable: dict[str, str] = field(default_factory=dict)  # server -> why it could not be reached


class BriefPostponed(RuntimeError):
    """A scheduled brief was not published because a server could not be reached."""


@asynccontextmanager
async def runtime(cfg: Config, *, in_memory: bool = False):
    """Connect to every configured app, open the ledger, and clean both up afterwards."""
    servers = {n: McpServer(n, s, cfg.data_dir) for n, s in cfg.servers.items()}
    ledger = Ledger(":memory:" if in_memory else cfg.db_path)
    llm = None
    if cfg.llm.get("enabled"):
        from .llm import DEFAULT_MODEL, Llm

        llm = Llm(cfg.llm.get("model", DEFAULT_MODEL), cfg.llm.get("preferences", ""))
    try:
        for server in servers.values():
            await server.connect()
        apps: dict[str, App] = {n: ADAPTERS[n](s) for n, s in servers.items() if n in ADAPTERS and n != "omnifocus"}
        if "omnifocus" in servers:
            apps["omnifocus"] = OmniFocus(servers["omnifocus"], today=lambda: datetime.now(cfg.timezone).date())
        unavailable = {n: why for n, s in servers.items() if (why := getattr(s, "unavailable", None))}
        yield Runtime(cfg, apps, ledger, llm, unavailable)
    finally:
        ledger.close()
        # Last opened, first closed: each transport's cancel scope nests inside the previous one.
        for server in reversed(list(servers.values())):
            await server.aclose()


async def _brief(cfg: Config, day: date, dry_run: bool, strict: bool = False) -> None:
    """With `strict` (scheduled runs), publish only when every server is reachable: a laptop
    half awake may reach Craft but not OmniFocus, and an empty brief would count as today's.
    By hand, publish what can be reached."""
    # Build every block first, so a config mistake is reported before anything is fetched.
    sections = build_sections(cfg.sections)
    destination = destinations.build({"type": "stdout"} if dry_run else cfg.destination, "brief.destination")
    async with runtime(cfg, in_memory=dry_run) as rt:
        if strict and rt.unavailable:
            raise BriefPostponed("；".join(rt.unavailable.values()))
        if not dry_run:
            # Republishing replaces the page, so first carry over anything ticked on the old one.
            await heartbeat(rt.ledger, rt.apps, day, cfg.sync_priority)
        ctx = Context(day=day, omnifocus=rt.apps.get("omnifocus"), craft=rt.apps.get("craft"),
                      ledger=rt.ledger, llm=rt.llm)
        await run_brief(BriefRuntime(day, cfg.brief_title, sections, ctx, destination, rt.ledger))


async def _add(cfg: Config, text: str, day: date, kind: str | None, yes: bool) -> None:
    async def confirm(plan: Plan) -> bool:
        print(plan.describe())
        return yes or input("执行？[y/N] ").strip().lower() in ("y", "yes")

    async with runtime(cfg) as rt:
        kinds = load_kinds(cfg.kinds, set(rt.apps))
        dispatcher = Dispatcher(kinds, rt.apps, rt.ledger, rt.llm, confirm)
        plan, outcome = await dispatcher.handle(text, today=day, kind=kind)
        if outcome is None:
            print("没有执行。")
            return
        if not plan.kind.needs_confirmation():
            print(plan.describe())
        for app, ref in outcome.created.items():
            print(f"✓ {app}: {ref}")
        for app, why in outcome.failed.items():
            print(f"✗ {app}: {why}（已排队，下次 sync 时重试）")


async def _sync(cfg: Config, day: date) -> None:
    async with runtime(cfg) as rt:
        retried = await Dispatcher(load_kinds(cfg.kinds), rt.apps, rt.ledger).retry_pending()
        if retried:
            print(f"补建了 {retried} 项。")
        print((await heartbeat(rt.ledger, rt.apps, day, cfg.sync_priority)).summary())


def _log(cfg: Config, message: str) -> None:
    print(f"{datetime.now(cfg.timezone):%m-%d %H:%M} {message}", flush=True)


def _published_today(cfg: Config, day: date) -> bool:
    ledger = Ledger(cfg.db_path)
    try:
        return ledger.sink_ref(day) is not None
    finally:
        ledger.close()


_seen = {"things": None}  # the last thing id the previous beat saw


async def _beat(cfg: Config, day: date) -> bool:
    """One heartbeat, with retries of failed creations. True if anything happened that
    should bring the next beat forward."""
    async with runtime(cfg) as rt:
        retried = await Dispatcher(load_kinds(cfg.kinds), rt.apps, rt.ledger).retry_pending()
        beat = await heartbeat(rt.ledger, rt.apps, day, cfg.sync_priority)
        things, waiting = rt.ledger.last_thing_id(), len(rt.ledger.pending())
    if retried:
        _log(cfg, f"补建了 {retried} 项。")
    if beat.summary() != "没有变化。":
        _log(cfg, beat.summary().replace("\n", "；"))
    new_things = _seen["things"] is not None and things > _seen["things"]
    _seen["things"] = things
    return bool(retried or beat.changes or beat.failed or beat.refused or waiting or new_things)


async def _sleep_wall(seconds: float) -> None:
    """Sleep by the wall clock, so a laptop that slept through it wakes up on time."""
    until = time.time() + seconds
    while (left := until - time.time()) > 0:
        await asyncio.sleep(min(left, 30))


async def _run(cfg: Config, *, now=None, sleep=_sleep_wall) -> None:
    now = now or (lambda: datetime.now(cfg.timezone))
    interval: float | None = None
    _log(cfg, "homecenter 开始运行")
    while True:
        moment = now()
        day = moment.date()
        active = False
        try:
            if brief_due(moment, published_today=_published_today(cfg, day)):
                await _brief(cfg, day, False, strict=True)
                _log(cfg, "简报已发布")
                active = True
        except BriefPostponed as exc:  # tried again next beat
            _log(cfg, f"简报推迟：{exc}")
            active = True
        except Exception as exc:  # the heartbeat goes on; the brief is tried again next beat
            _log(cfg, f"简报失败：{exc}")
        try:
            active = await _beat(cfg, day) or active
        except Exception as exc:
            _log(cfg, f"心跳失败：{exc}")
        interval = next_interval(interval, active=active, now=moment)
        await sleep(interval)


async def _login(cfg: Config, name: str) -> None:
    server = McpServer(name, cfg.servers[name], cfg.data_dir, interactive=True)
    try:
        await server.connect(required=True)
        print(f"已登录 {name}，令牌保存在 {cfg.data_dir / 'tokens' / (name + '.json')}")
    finally:
        await server.aclose()


def _print_blocks() -> None:
    for heading, registry in [("来源 source", sources), ("加工 step", steps), ("去向 destination", destinations)]:
        print(heading)
        for name, cls in sorted(registry.types().items()):
            doc = (cls.__doc__ or "").strip().splitlines()
            print(f"  {name:12} {doc[0] if doc else ''}")
            for line in doc[1:]:
                print(f"  {'':12} {line.strip()}" if line.strip() else "")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="homecenter")
    parser.add_argument("--config", default="config.toml")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("add", help="dispatch one thing to the apps its kind names")
    add.add_argument("text")
    add.add_argument("--kind", help="skip recognition and use this kind")
    add.add_argument("--yes", action="store_true", help="do not ask before acting")
    sub.add_parser("sync", help="one heartbeat: bring every copy of each thing into line")
    sub.add_parser("run", help="keep running: heartbeat at a varying pace, the brief from 7:00")
    brief = sub.add_parser("brief", help="build and publish the daily brief")
    brief.add_argument("--date", help="YYYY-MM-DD; default is today in the configured timezone")
    brief.add_argument("--dry-run", action="store_true", help="print the brief instead of publishing")
    login = sub.add_parser("login", help="one-time browser login to an OAuth MCP server")
    login.add_argument("server")
    sub.add_parser("blocks", help="list the building blocks a brief section can use")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING)

    if args.command == "blocks":
        return _print_blocks()
    try:
        cfg = load_config(args.config, servers=[args.server] if args.command == "login" else None)
        today = datetime.now(cfg.timezone).date()
        if args.command == "login":
            asyncio.run(_login(cfg, args.server))
        elif args.command == "brief":
            asyncio.run(_brief(cfg, date.fromisoformat(args.date) if args.date else today, args.dry_run))
        elif args.command == "add":
            asyncio.run(_add(cfg, args.text, today, args.kind, args.yes))
        elif args.command == "sync":
            asyncio.run(_sync(cfg, today))
        elif args.command == "run":
            asyncio.run(_run(cfg))
    except ValueError as exc:  # a config mistake: say what and where, without a traceback
        parser.exit(2, f"配置有误：{exc}\n")


if __name__ == "__main__":
    main()
