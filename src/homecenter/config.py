"""Configuration: one TOML file, read once."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo


@dataclass(frozen=True)
class ServerConfig:
    url: str
    auth: str = "none"  # "none" or "oauth"
    # Where the OAuth server sends the browser after login. The server must accept it.
    redirect_uri: str = "http://localhost:8765/callback"


@dataclass(frozen=True)
class Config:
    timezone: ZoneInfo
    data_dir: Path
    servers: dict[str, ServerConfig]
    brief_title: str
    destination: dict[str, Any]  # {type = "craft", ...}; built by blocks.destinations
    sections: list[dict[str, Any]]  # raw [[brief.sections]]; built by sections.build_sections
    llm: dict[str, Any] = field(default_factory=dict)
    kinds: list[dict[str, Any]] = field(default_factory=list)  # raw [[kinds]]; built by kinds.load_kinds
    # On a sync conflict the app listed first wins.
    sync_priority: list[str] = field(default_factory=lambda: ["omnifocus"])

    @property
    def db_path(self) -> Path:
        return self.data_dir / "homecenter.db"


def _expand(value: str) -> str:
    """Let secrets such as the Craft link come from the environment: "${CRAFT_MCP_URL}"."""
    expanded = os.path.expandvars(value)
    if "${" in expanded:
        raise ValueError(f"environment variable not set in config value: {value}")
    return expanded


def load_config(path: str | Path, servers: list[str] | None = None) -> Config:
    """Read the config. With `servers`, only those servers are loaded, so only their
    secrets need to be set (logging in to one server must not need another's link)."""
    raw = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    all_servers = raw.get("servers", {})
    for name in servers or []:
        if name not in all_servers:
            raise ValueError(f"没有 [servers.{name}]")
    brief = raw.get("brief", {})
    return Config(
        timezone=ZoneInfo(raw.get("timezone", "America/Vancouver")),
        data_dir=Path(_expand(raw.get("data_dir", "data"))),
        servers={
            name: ServerConfig(
                url=_expand(s["url"]),
                auth=s.get("auth", "none"),
                **({"redirect_uri": s["redirect_uri"]} if "redirect_uri" in s else {}),
            )
            for name, s in all_servers.items()
            if servers is None or name in servers
        },
        brief_title=brief.get("title", "每日简报"),
        destination=brief.get("destination", {"type": "craft"}),
        sections=brief.get("sections", []),
        llm=raw.get("llm", {}),
        kinds=raw.get("kinds", []),
        sync_priority=raw.get("sync", {}).get("priority", ["omnifocus"]),
    )
