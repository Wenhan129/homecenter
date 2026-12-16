"""Command line: `homecenter brief`, `homecenter login <server>`, `homecenter slots`."""

from __future__ import annotations

import argparse
import asyncio
import logging
from datetime import date, datetime

from .config import Config, load_config
from .connectors.craft import Craft
from .connectors.omnifocus import OmniFocus
from .mcp_client import McpServer
from .pipeline import BriefRuntime, run_brief
from .sinks import build_sink
from .slots import SlotContext, build_slot, slot_types
from .store import Store


async def _brief(cfg: Config, day: date, dry_run: bool) -> None:
    servers = {n: McpServer(n, s, cfg.data_dir) for n, s in cfg.servers.items()}
    store = Store(":memory:" if dry_run else cfg.db_path)
    llm = None
    if cfg.llm.get("enabled"):
        from .llm import DEFAULT_MODEL, Llm

        llm = Llm(cfg.llm.get("model", DEFAULT_MODEL), cfg.llm.get("preferences", ""))
    try:
        for server in servers.values():
            await server.connect()
        ctx = SlotContext(
            day=day,
            omnifocus=OmniFocus(servers["omnifocus"]) if "omnifocus" in servers else None,
            store=store,
            llm=llm,
        )
        craft = Craft(servers["craft"]) if "craft" in servers else None
        sink = build_sink("stdout" if dry_run else cfg.brief_sink, cfg.brief_sink_options, craft)
        slots = [build_slot(s.type, s.name, s.title, s.options) for s in cfg.slots]
        await run_brief(BriefRuntime(day, cfg.brief_title, slots, ctx, sink, store))
    finally:
        store.close()
        for server in servers.values():
            await server.aclose()


async def _login(cfg: Config, name: str) -> None:
    server = McpServer(name, cfg.servers[name], cfg.data_dir, interactive=True)
    try:
        await server.connect(required=True)
        print(f"已登录 {name}，令牌保存在 {cfg.data_dir / 'tokens' / (name + '.json')}")
    finally:
        await server.aclose()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="homecenter")
    parser.add_argument("--config", default="config.toml")
    parser.add_argument("-v", "--verbose", action="store_true")
    sub = parser.add_subparsers(dest="command", required=True)
    brief = sub.add_parser("brief", help="build and publish the daily brief")
    brief.add_argument("--date", help="YYYY-MM-DD; default is today in the configured timezone")
    brief.add_argument("--dry-run", action="store_true", help="print the brief instead of publishing")
    login = sub.add_parser("login", help="one-time browser login to an OAuth MCP server")
    login.add_argument("server")
    sub.add_parser("slots", help="list the available slot types")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING)

    if args.command == "slots":
        for name, cls in sorted(slot_types().items()):
            doc = (cls.__doc__ or "").strip().splitlines()[0] if cls.__doc__ else ""
            print(f"{name:22} {doc}")
        return
    cfg = load_config(args.config)
    if args.command == "login":
        asyncio.run(_login(cfg, args.server))
    elif args.command == "brief":
        day = date.fromisoformat(args.date) if args.date else datetime.now(cfg.timezone).date()
        asyncio.run(_brief(cfg, day, args.dry_run))


if __name__ == "__main__":
    main()
