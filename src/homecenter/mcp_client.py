"""A thin wrapper over the MCP SDK: connect to one server, call tools, get text back.

OAuth servers need one interactive login (`homecenter login <server>`); after
that the stored refresh token keeps unattended runs working.
"""

from __future__ import annotations

import fcntl
import json
import logging
import os
import tempfile
import time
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


_EXPIRED = 1.0  # a moment in 1970
_replace = os.replace  # a seam for tests: patching os.replace itself would affect the whole process


class _HideLoginRequired(logging.Filter):
    """The SDK logs every failed OAuth flow with a traceback before raising it. A login
    demand is ours to handle (retry with the refresh token, or say so plainly), so keep
    it out of the logs; every other OAuth error is still logged."""

    def filter(self, record: logging.LogRecord) -> bool:
        return not (record.exc_info and isinstance(record.exc_info[1], LoginRequired))


logging.getLogger("mcp.client.auth.oauth2").addFilter(_HideLoginRequired())


class FileTokenStorage:
    """OAuth tokens and client registration for one server, in one private JSON file.

    Next to the tokens it keeps `obtained_at`, when they were issued. The token
    itself only says "valid for 3600 seconds", so without it a new process cannot
    tell the access token has expired, sends it anyway, and the SDK answers the
    server's 401 with a browser login instead of using the refresh token.
    """

    def __init__(self, path: Path):
        self._path = path

    def _read(self) -> dict:
        try:
            return json.loads(self._path.read_text())
        except FileNotFoundError:
            return {}

    def _write(self, data: dict) -> None:
        """Replace the file in one step: a heartbeat and a brief may refresh at the same
        moment, and a reader must never see half a file (it would lose the login)."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._remove_leftovers()
        fd, tmp = tempfile.mkstemp(dir=self._path.parent, prefix=f".{self._path.name}.")  # mode 0600
        try:
            with os.fdopen(fd, "w") as f:
                json.dump(data, f)
            _replace(tmp, self._path)
        except BaseException:
            os.unlink(tmp)
            raise

    def _update(self, change) -> None:
        """Read, change and write back under an exclusive lock, so a process that refreshed
        at the same moment cannot have its new tokens overwritten with stale ones."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with open(self._path.parent / f".{self._path.name}.lock", "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            data = change(self._read())
            if data is not None:
                self._write(data)

    def _remove_leftovers(self) -> None:
        """Temp copies left by a process killed mid-save (SIGKILL skips the cleanup above)."""
        lock = f".{self._path.name}.lock"
        for p in self._path.parent.glob(f".{self._path.name}.*"):
            try:
                if p.name != lock and time.time() - p.stat().st_mtime > 60:
                    p.unlink()
            except FileNotFoundError:
                pass

    async def get_tokens(self) -> OAuthToken | None:
        raw = self._read().get("tokens")
        return OAuthToken.model_validate(raw) if raw else None

    async def set_tokens(self, tokens: OAuthToken) -> None:
        self._update(lambda d: {**d, "tokens": tokens.model_dump(mode="json"), "obtained_at": time.time()})

    def expires_at(self) -> float | None:
        """When the stored access token stops working; None if it has no lifetime (trust it,
        a 401 still leads to a refresh). A file from before `obtained_at` was kept counts
        as long expired: 1.0, not 0, because the SDK reads a falsy expiry as "never"."""
        data = self._read()
        tokens = data.get("tokens")
        if not tokens or not tokens.get("expires_in"):
            return None
        if "obtained_at" not in data:
            return _EXPIRED
        return data["obtained_at"] + tokens["expires_in"]

    def has_refresh_token(self) -> bool:
        return bool((self._read().get("tokens") or {}).get("refresh_token"))

    def mark_expired(self) -> None:
        self._update(lambda d: {**d, "obtained_at": _EXPIRED - d["tokens"].get("expires_in", 0)}
                     if d.get("tokens") else None)

    async def get_client_info(self) -> OAuthClientInformationFull | None:
        raw = self._read().get("client")
        return OAuthClientInformationFull.model_validate(raw) if raw else None

    async def set_client_info(self, client_info: OAuthClientInformationFull) -> None:
        self._update(lambda d: {**d, "client": client_info.model_dump(mode="json")})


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


async def _refuse_interactive_callback() -> AuthorizationCodeResult:
    # The SDK checks for a callback before it calls the redirect handler, so without
    # this an unattended run fails with "No callback handler" instead of LoginRequired.
    raise LoginRequired("需要先登录：运行 `homecenter login <server>`")


class _StoredExpiryProvider(OAuthClientProvider):
    """The SDK's provider, told when the stored access token expires, so that a new
    process refreshes it first instead of sending a stale one."""

    async def _initialize(self) -> None:
        await super()._initialize()
        storage = self.context.storage
        if self.context.current_tokens and isinstance(storage, FileTokenStorage):
            self.context.token_expiry_time = storage.expires_at()


def token_storage(name: str, data_dir: Path) -> FileTokenStorage:
    return FileTokenStorage(data_dir / "tokens" / f"{name}.json")


def _oauth(server: ServerConfig, storage: FileTokenStorage, interactive: bool) -> OAuthClientProvider:
    return _StoredExpiryProvider(
        server_url=server.url,
        client_metadata=OAuthClientMetadata(
            client_name="homecenter",
            redirect_uris=[server.redirect_uri],
            grant_types=["authorization_code", "refresh_token"],
            response_types=["code"],
            token_endpoint_auth_method="none",
        ),
        storage=storage,
        redirect_handler=_print_authorize_url if interactive else _refuse_interactive_login,
        callback_handler=_read_redirected_url if interactive else _refuse_interactive_callback,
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
        self._storage = token_storage(name, data_dir) if server.auth == "oauth" else None
        self._stack = AsyncExitStack()
        self._client: Client | None = None
        self._unavailable: str | None = None

    async def connect(self, *, required: bool = False) -> None:
        if self._client is not None:
            return
        storage = self._storage
        expires = storage.expires_at() if storage else None
        looked_fresh = expires is None or expires > time.time()  # so the SDK did not refresh
        try:
            try:
                await self._open()
            except BaseException as exc:
                # The token looked fresh but the server refused it (a clock out of step, or a
                # token revoked early): the SDK then wants a browser login. A refresh token may
                # still work, so mark the access token expired and try once more. If the SDK
                # already refreshed and that was refused, another try would only repeat it.
                if (self._interactive or not looked_fresh or not _is_login_required(exc)
                        or not storage or not storage.has_refresh_token()):
                    raise
                await self._stack.aclose()
                self._stack = AsyncExitStack()
                storage.mark_expired()
                await self._open()
        except BaseException as exc:
            if required or isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            reason = _root_cause(exc)
            self._unavailable = f"连不上 {self.name}：{reason}"

    async def _open(self) -> None:
        auth = None
        if self._server.auth == "oauth":
            auth = _oauth(self._server, self._storage, self._interactive)
        http = await self._stack.enter_async_context(create_mcp_http_client(auth=auth))
        transport = streamable_http_client(self._server.url, http_client=http)
        self._client = await self._stack.enter_async_context(Client(transport))

    @property
    def unavailable(self) -> str | None:
        """Why the last connect failed, or None if connected (or never tried)."""
        return self._unavailable if self._client is None else None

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


def _is_login_required(exc: BaseException) -> bool:
    if isinstance(exc, BaseExceptionGroup):
        return exc.subgroup(lambda e: isinstance(e, LoginRequired)) is not None
    return isinstance(exc, LoginRequired)


def _root_cause(exc: BaseException) -> str:
    """The innermost message of an exception group, which is what anyio raises."""
    while isinstance(exc, BaseExceptionGroup) and exc.exceptions:
        exc = exc.exceptions[0]
    return str(exc)[:200] or type(exc).__name__
