"""Keeping an OAuth login alive across runs, against a fake authorization server.

Every heartbeat and brief is a new process, so the access token (1 hour) has
usually expired by the next run. The stored refresh token must be used then,
without a browser.
"""

from __future__ import annotations

import json
import os
import stat
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx2
import pytest

from homecenter import mcp_client
from homecenter.config import ServerConfig
from homecenter.mcp_client import FileTokenStorage, LoginRequired, McpServer, _is_login_required, _oauth, token_storage

URL = "https://tasks.test/mcp"
SERVER = ServerConfig(url=URL, auth="oauth", redirect_uri="https://tasks.test/callback")
CLIENT = {"client_id": "made-up-client", "redirect_uris": ["https://tasks.test/callback"],
          "token_endpoint_auth_method": "none", "grant_types": ["authorization_code", "refresh_token"],
          "response_types": ["code"]}


def _token_file(data_dir: Path, *, obtained_at: float | None, access="old-access", refresh="old-refresh") -> Path:
    path = data_dir / "tokens" / "tasks.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"client": CLIENT, "tokens": {"access_token": access, "token_type": "Bearer",
                                         "expires_in": 3600, "refresh_token": refresh, "scope": "tasks"}}
    if obtained_at is not None:
        data["obtained_at"] = obtained_at
    path.write_text(json.dumps(data))
    return path


class FakeAuthServer:
    """Accepts one access token; trades the current refresh token for a new pair."""

    def __init__(self, access="old-access", refresh="old-refresh"):
        self.access, self.refresh = access, refresh
        self.seen: list[str] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/token":
            form = dict(x.split("=", 1) for x in request.content.decode().split("&"))
            self.seen.append(f"refresh with {form.get('refresh_token')}")
            if form.get("grant_type") != "refresh_token" or form.get("refresh_token") != self.refresh:
                return httpx2.Response(400, json={"error": "invalid_grant"})
            self.access, self.refresh = "new-access", "new-refresh"
            return httpx2.Response(200, json={"access_token": self.access, "token_type": "Bearer",
                                              "expires_in": 3600, "refresh_token": self.refresh})
        if request.headers.get("authorization") == f"Bearer {self.access}":
            self.seen.append("request ok")
            return httpx2.Response(200, json={})
        self.seen.append("request refused")
        return httpx2.Response(401, headers={"www-authenticate": "Bearer"})


async def _get(data_dir: Path, server: FakeAuthServer) -> int:
    auth = _oauth(SERVER, token_storage("tasks", data_dir), interactive=False)
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(server), auth=auth) as client:
        return (await client.get(URL)).status_code


async def test_a_stored_token_past_its_expiry_is_refreshed_before_the_request(tmp_path):
    path = _token_file(tmp_path, obtained_at=time.time() - 2 * 3600)
    server = FakeAuthServer(access="expired-long-ago")  # the stored one is no longer accepted
    assert await _get(tmp_path, server) == 200
    assert server.seen == ["refresh with old-refresh", "request ok"]
    saved = json.loads(path.read_text())
    assert saved["tokens"]["refresh_token"] == "new-refresh"  # the rotated one, or the next run is locked out
    assert time.time() - saved["obtained_at"] < 60


async def test_a_token_file_from_before_obtained_times_were_kept_is_refreshed(tmp_path):
    _token_file(tmp_path, obtained_at=None)
    server = FakeAuthServer(access="expired-long-ago")
    assert await _get(tmp_path, server) == 200
    assert server.seen[0] == "refresh with old-refresh"


async def test_a_fresh_token_is_used_as_it_is(tmp_path):
    _token_file(tmp_path, obtained_at=time.time() - 60)
    server = FakeAuthServer()
    assert await _get(tmp_path, server) == 200
    assert server.seen == ["request ok"]


def test_a_write_that_fails_halfway_leaves_the_old_tokens_intact(tmp_path, monkeypatch):
    path = _token_file(tmp_path, obtained_at=1.0)
    before = path.read_text()
    storage = FileTokenStorage(path)

    def broken_replace(src, dst):
        raise OSError("disk full")  # the new file was written but never put in place

    monkeypatch.setattr(mcp_client, "_replace", broken_replace)
    with pytest.raises(OSError):
        storage._write({"tokens": {}})
    assert path.read_text() == before
    assert [p.name for p in path.parent.iterdir()] == ["tasks.json"]  # no temp file left behind


async def test_the_token_file_stays_private(tmp_path):
    path = tmp_path / "tokens" / "tasks.json"
    from mcp.shared.auth import OAuthToken

    await FileTokenStorage(path).set_tokens(OAuthToken(access_token="a", token_type="Bearer", expires_in=3600))
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600


async def test_a_login_demand_with_a_refresh_token_at_hand_retries_once_with_a_refresh(tmp_path, monkeypatch):
    # The clock may disagree with the server: the token looks fresh, the server says 401,
    # and the SDK asks for a browser login. Before giving up, mark it expired and retry.
    path = _token_file(tmp_path, obtained_at=time.time())
    attempts = []

    @asynccontextmanager
    async def fake_http(auth=None):
        yield auth

    class FakeClient:
        def __init__(self, transport):
            pass

        async def __aenter__(self):
            expired = json.loads(path.read_text())["obtained_at"] < time.time() - 3600
            attempts.append("expired" if expired else "fresh")
            if not expired:
                raise BaseExceptionGroup("connect", [LoginRequired("需要先登录")])
            return self

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(mcp_client, "create_mcp_http_client", fake_http)
    monkeypatch.setattr(mcp_client, "streamable_http_client", lambda url, http_client: None)
    monkeypatch.setattr(mcp_client, "Client", FakeClient)

    server = McpServer("tasks", SERVER, tmp_path)
    await server.connect(required=True)
    assert attempts == ["fresh", "expired"]
    await server.aclose()


async def test_without_a_refresh_token_a_login_demand_is_reported_not_retried(tmp_path, monkeypatch):
    path = tmp_path / "tokens" / "tasks.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"client": CLIENT}))
    attempts = []

    @asynccontextmanager
    async def fake_http(auth=None):
        yield auth

    class FakeClient:
        def __init__(self, transport):
            pass

        async def __aenter__(self):
            attempts.append(1)
            raise BaseExceptionGroup("connect", [LoginRequired("需要先登录")])

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(mcp_client, "create_mcp_http_client", fake_http)
    monkeypatch.setattr(mcp_client, "streamable_http_client", lambda url, http_client: None)
    monkeypatch.setattr(mcp_client, "Client", FakeClient)

    server = McpServer("tasks", SERVER, tmp_path)
    await server.connect()
    assert attempts == [1]
    assert "需要先登录" in server._unavailable


async def test_a_rejected_refresh_token_ends_in_a_clear_login_request(tmp_path):
    _token_file(tmp_path, obtained_at=time.time() - 2 * 3600, refresh="revoked")
    server = FakeAuthServer(access="expired-long-ago", refresh="something-else")
    with pytest.raises(LoginRequired, match="homecenter login"):
        await _get(tmp_path, server)
    assert server.seen[0] == "refresh with revoked"


def test_a_login_demand_is_not_logged_as_an_oauth_error_but_other_errors_are(caplog):
    import logging

    log = logging.getLogger("mcp.client.auth.oauth2")
    for exc in (LoginRequired("需要先登录"), RuntimeError("token endpoint down")):
        try:
            raise exc
        except Exception:
            log.exception("OAuth flow error")
    assert [r.exc_info[1].__class__.__name__ for r in caplog.records] == ["RuntimeError"]


def test_marking_expired_waits_for_a_concurrent_save_and_keeps_its_tokens(tmp_path):
    import fcntl
    import threading

    path = _token_file(tmp_path, obtained_at=time.time(), refresh="r1")
    storage = FileTokenStorage(path)
    lock = open(path.parent / ".tasks.json.lock", "a")
    fcntl.flock(lock, fcntl.LOCK_EX)  # another process is in the middle of saving
    marker = threading.Thread(target=storage.mark_expired)
    marker.start()
    time.sleep(0.2)
    assert marker.is_alive()  # waits instead of reading the file now
    data = json.loads(path.read_text())
    data["tokens"]["refresh_token"] = "r2"  # the other process's rotated token
    storage._write(data)
    fcntl.flock(lock, fcntl.LOCK_UN)
    lock.close()
    marker.join(5)
    saved = json.loads(path.read_text())
    assert saved["tokens"]["refresh_token"] == "r2"
    assert saved["obtained_at"] + 3600 <= 1.0


async def test_a_refresh_already_refused_is_not_tried_a_second_time(tmp_path, monkeypatch):
    _token_file(tmp_path, obtained_at=time.time() - 2 * 3600)  # expired: the SDK refreshes first
    attempts = []

    @asynccontextmanager
    async def fake_http(auth=None):
        yield auth

    class FakeClient:
        def __init__(self, transport):
            pass

        async def __aenter__(self):
            attempts.append(1)
            raise BaseExceptionGroup("connect", [LoginRequired("需要先登录")])  # that refresh was refused

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(mcp_client, "create_mcp_http_client", fake_http)
    monkeypatch.setattr(mcp_client, "streamable_http_client", lambda url, http_client: None)
    monkeypatch.setattr(mcp_client, "Client", FakeClient)
    await McpServer("tasks", SERVER, tmp_path).connect()
    assert attempts == [1]


def test_a_login_demand_anywhere_in_an_exception_group_is_recognised():
    nested = BaseExceptionGroup("tg", [RuntimeError("closed"), BaseExceptionGroup("auth", [LoginRequired("x")])])
    assert _is_login_required(nested)
    assert not _is_login_required(BaseExceptionGroup("tg", [RuntimeError("closed")]))


def test_a_token_without_a_lifetime_is_trusted_not_refreshed_every_run(tmp_path):
    path = _token_file(tmp_path, obtained_at=time.time())
    data = json.loads(path.read_text())
    del data["tokens"]["expires_in"]
    path.write_text(json.dumps(data))
    assert FileTokenStorage(path).expires_at() is None


def test_temp_copies_left_by_a_killed_save_are_removed_on_the_next_save(tmp_path):
    path = _token_file(tmp_path, obtained_at=1.0)
    stale, fresh = path.parent / ".tasks.json.dead1", path.parent / ".tasks.json.busy2"
    for p in (stale, fresh):
        p.write_text("{}")
    os.utime(stale, (time.time() - 120, time.time() - 120))
    FileTokenStorage(path)._write({"tokens": {}})
    assert not stale.exists() and fresh.exists()  # a save in progress elsewhere is left alone
