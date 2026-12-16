"""Craft over its MCP link. Craft's tools take one command string each."""

from __future__ import annotations

import json
import re
from datetime import date

from ..mcp_client import McpServer

_PAGE_ID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def _quote(value: str) -> str:
    """Quote one argument of a Craft command string."""
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


class Craft:
    def __init__(self, server: McpServer):
        self._server = server

    async def write(self, command: str) -> str:
        return await self._server.call("craft_write", {"command": command})

    async def delete_block(self, block_id: str) -> None:
        await self.write(f"blocks delete --id {block_id}")

    async def add_page(self, title: str, markdown: str, *, day: date | None, parent: str | None) -> str:
        """Add a sub-page holding `markdown` to a daily note or a document; return its block id."""
        target = f"--date {day.isoformat()}" if parent is None else f"--id {parent}"
        page = json.dumps({"type": "page", "markdown": title}, ensure_ascii=False)
        out = await self.write(f"blocks add {target} --position start --json '{page}'")
        found = _PAGE_ID.search(out)
        if not found:
            raise RuntimeError(f"Craft did not return the new page's id: {out[:200]}")
        page_id = found.group(0)
        await self.write(f"blocks add --id {page_id} --markdown {_quote(markdown)}")
        return page_id
