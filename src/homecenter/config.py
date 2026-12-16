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
class SlotConfig:
    """One entry of `[[brief.slots]]`: which slot type, and its own options."""

    type: str
    name: str
    title: str | None
    options: dict[str, Any]


@dataclass(frozen=True)
class Config:
    timezone: ZoneInfo
    data_dir: Path
    servers: dict[str, ServerConfig]
    brief_title: str
    brief_sink: str
    brief_sink_options: dict[str, Any]
    slots: list[SlotConfig]
    llm: dict[str, Any] = field(default_factory=dict)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "homecenter.db"


def _expand(value: str) -> str:
    """Let secrets such as the Craft link come from the environment: "${CRAFT_MCP_URL}"."""
    expanded = os.path.expandvars(value)
    if "${" in expanded:
        raise ValueError(f"environment variable not set in config value: {value}")
    return expanded


def load_config(path: str | Path) -> Config:
    raw = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    brief = raw.get("brief", {})
    slots = []
    for entry in brief.get("slots", []):
        entry = dict(entry)
        slot_type = entry.pop("type")
        slots.append(
            SlotConfig(
                type=slot_type,
                name=entry.pop("name", slot_type),
                title=entry.pop("title", None),
                options=entry,
            )
        )
    names = [s.name for s in slots]
    if len(names) != len(set(names)):
        raise ValueError("brief.slots: two slots share a name; give one of them a `name`")
    return Config(
        timezone=ZoneInfo(raw.get("timezone", "America/Vancouver")),
        data_dir=Path(_expand(raw.get("data_dir", "data"))),
        servers={
            name: ServerConfig(
                url=_expand(s["url"]),
                auth=s.get("auth", "none"),
                **({"redirect_uri": s["redirect_uri"]} if "redirect_uri" in s else {}),
            )
            for name, s in raw.get("servers", {}).items()
        },
        brief_title=brief.get("title", "每日简报"),
        brief_sink=brief.get("sink", "craft"),
        brief_sink_options=brief.get("sink_options", {}),
        slots=slots,
        llm=raw.get("llm", {}),
    )
