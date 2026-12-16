"""A thin wrapper over the MCP SDK: connect to one server, call tools, get text back.

OAuth servers need one interactive login (`homecenter login <server>`); after
that the stored refresh token keeps unattended runs working.
"""

from __future__ import annotations

import json
import os
from contextlib import AsyncExitStack
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from mcp import Client
from mcp.client.auth import OAuthClientProvider
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client
from mcp.shared.auth import (
    AuthorizationCodeResult,
    OAuthClientInformationFull,
    OAuthClientMetadata,
    OAuthToken,
)

from .config import ServerConfig

class McpError(RuntimeError):
    pass


class LoginRequired(McpError):
    pass


class FileTokenStorage:
    """OAuth tokens and client registration for one server, in one private JSON file."""

    def __init__(self, path: Path):
        self._path = path

    def _read(self) -> dict:
        try:
            return json.loads(self._path.read_text())
        except FileNotFoundError:
            return {}

    def _write(self, data: dict) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self._path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(data, f)

    async def get_tokens(self) -> OAuthToken | None:
        raw = self._read().get("tokens")
        return OAuthToken.model_validate(raw) if raw else None

    async def set_tokens(self, tokens: OAuthToken) -> None:
        self._write({**self._read(), "tokens": tokens.model_dump(mode="json")})

    async def get_client_info(self) -> OAuthClientInformationFull | None:
        raw = self._read().get("client")
        return OAuthClientInformationFull.model_validate(raw) if raw else None

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        self._write({**self._read(), "client": client_info.model_dump(mode="json")})


async def _print_authorize_url(url: str) -> None:
    print("\n在浏览器里打开下面的链接并授权：\n")
    print(url)
    print(
        "\n授权后浏览器会跳转到回调地址，页面可能显示无法打开，这是正常的。"
        "\n把地址栏里完整的地址复制到这里："
    )


async def _read_redirected_url() -> AuthorizationCodeResult:
    query = parse_qs(urlparse(input("> ").strip()).query)
    if "code" not in query:
        raise McpError("粘贴的地址里没有授权码（code）")
    return AuthorizationCodeResult(
        code=query["code"][0],
        state=query.get("state", [None])[0],
        iss=query.get("iss", [None])[0],
    )


async def _refuse_interactive_login(_url: str) -> None:
    raise LoginRequired("需要先登录：运行 `homecenter login <server>`")


def _oauth(name: str, server: ServerConfig, data_dir: Path, interactive: bool) -> OAuthClientProvider:
    return OAuthClientProvider(
        server_url=server.url,
        client_metadata=OAuthClientMetadata(
            client_name="homecenter",
            redirect_uris=[server.redirect_uri],
            grant_types=["authorization_code", "refresh_token"],
            response_types=["code"],
            token_endpoint_auth_method="none",
        ),
        storage=FileTokenStorage(data_dir / "tokens" / f"{name}.json"),
        redirect_handler=_print_authorize_url if interactive else _refuse_interactive_login,
        callback_handler=_read_redirected_url if interactive else None,
    )


class McpServer:
    """One MCP server.

    `connect()` and `aclose()` must run in the same task (the MCP transport
    requires it), so connect up front rather than from inside a pipeline node.
    A server that cannot be reached does not stop the run: calls to it raise
    McpError, which costs only the sections that needed it.
    """

    def __init__(self, name: str, server: ServerConfig, data_dir: Path, *, interactive: bool = False):
        self.name = name
        self._server = server
        self._data_dir = data_dir
        self._interactive = interactive
        self._stack = AsyncExitStack()
        self._client: Client | None = None
        self._unavailable: str | None = None

    async def connect(self, *, required: bool = False) -> None:
        if self._client is not None:
            return
        try:
            auth = None
            if self._server.auth == "oauth":
                auth = _oauth(self.name, self._server, self._data_dir, self._interactive)
            http = await self._stack.enter_async_context(create_mcp_http_client(auth=auth))
            transport = streamable_http_client(self._server.url, http_client=http)
            self._client = await self._stack.enter_async_context(Client(transport))
        except BaseException as exc:
            if required or isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            reason = _root_cause(exc)
            self._unavailable = f"连不上 {self.name}：{reason}"

    async def call(self, tool: str, arguments: dict) -> str:
        """Call a tool and return its text output. Raises McpError on a tool error."""
        if self._client is None:
            raise McpError(self._unavailable or f"{self.name} 还没有连接")
        result = await self._client.call_tool(tool, arguments)
        text = "\n".join(c.text for c in result.content if getattr(c, "type", "") == "text")
        if result.is_error:
            raise McpError(f"{self.name}.{tool}: {text[:500]}")
        return text

    async def aclose(self) -> None:
        await self._stack.aclose()
        self._client = None


def _root_cause(exc: BaseException) -> str:
    """The innermost message of an exception group, which is what anyio raises."""
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    return str(exc)[:200] or type(exc).__name__
