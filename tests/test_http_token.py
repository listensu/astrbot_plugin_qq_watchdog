"""OneBot HTTP Token 鉴权支持测试（v1.4.5）。"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from astrbot.api.star import StarTools  # noqa: E402
from astrbot_plugin_qq_watchdog import probe as probe_mod  # noqa: E402
from astrbot_plugin_qq_watchdog import web_mixin as web_mod  # noqa: E402
from astrbot_plugin_qq_watchdog.group_watch import GroupEventWatcher  # noqa: E402
from astrbot_plugin_qq_watchdog.main import QQWatchdogPlugin  # noqa: E402
from astrbot_plugin_qq_watchdog.probe import (  # noqa: E402
    PlatformProbe,
    _auth_headers,
    detect_onebot_http_api,
)


class FakeResponse:
    def __init__(self, status_code: int = 200, payload=None):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class RecordingClient:
    """记录每次 GET 的 URL 与请求头，按路由返回响应。"""

    calls: list[tuple[str, dict | None]] = []

    def __init__(self, routes: dict, *args, **kwargs):  # noqa: ANN002, ARG002
        self.routes = routes

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args) -> bool:  # noqa: ANN002
        return False

    async def get(self, url: str, headers: dict | None = None, **kwargs):
        del kwargs
        RecordingClient.calls.append((url, headers))
        result = self.routes.get(url)
        if callable(result):
            result = result(headers)
        if isinstance(result, Exception):
            raise result
        if result is None:
            raise ConnectionError("connection refused")
        return result


def _patch_client(monkeypatch, routes: dict) -> None:
    RecordingClient.calls = []
    monkeypatch.setattr(
        probe_mod.httpx,
        "AsyncClient",
        lambda *args, **kwargs: RecordingClient(routes, *args, **kwargs),
    )


def _bearer_route(payload, token: str = "secret"):
    def handler(headers: dict | None):
        if (headers or {}).get("Authorization") != f"Bearer {token}":
            return FakeResponse(403, {"message": "token verify failed!"})
        return FakeResponse(200, payload)

    return handler


class FakeMeta:
    def __init__(self, pid: str = "aiocqhttp", name: str = "aiocqhttp") -> None:
        self.id = pid
        self.name = name


class FakeInst:
    def meta(self):
        return FakeMeta()


class FakePM:
    platform_insts = [FakeInst()]


class FakeContext:
    def __init__(self) -> None:
        self.platform_manager = FakePM()
        self.registered_web_apis: list = []

    async def get_locale(self, umo=None) -> str:  # noqa: ARG002
        return "zh-CN"

    def get_platform_inst(self, platform_id):  # noqa: ARG002
        return None

    def register_web_api(self, route, handler, methods, desc) -> None:
        self.registered_web_apis.append((route, handler, methods, desc))


class FakeConfig(dict):
    def save_config(self) -> None:
        self["_saved"] = True


def make_plugin(tmp_path, monkeypatch, cfg: dict | None = None) -> QQWatchdogPlugin:
    monkeypatch.setattr(
        StarTools, "get_data_dir", classmethod(lambda cls, n=None: tmp_path)
    )
    return QQWatchdogPlugin(FakeContext(), config=FakeConfig(cfg or {}))


def test_auth_headers_normalizes_token() -> None:
    assert _auth_headers("") == {}
    assert _auth_headers("  ") == {}
    assert _auth_headers("abc") == {"Authorization": "Bearer abc"}
    assert _auth_headers("Bearer abc") == {"Authorization": "Bearer abc"}
    assert _auth_headers("  bearer   abc  ") == {"Authorization": "Bearer abc"}


def test_detect_sends_token_and_reports_403_hint(monkeypatch) -> None:
    payload = {"status": "ok", "retcode": 0, "data": {"online": True, "good": True}}
    routes = {
        "http://127.0.0.1:3000/get_status": _bearer_route(payload),
        "http://127.0.0.1:3001/get_status": FakeResponse(403, {}),
        "http://127.0.0.1:5700/get_status": FakeResponse(403, {}),
        "http://127.0.0.1:6700/get_status": FakeResponse(403, {}),
    }
    _patch_client(monkeypatch, routes)

    results = asyncio.run(
        detect_onebot_http_api(ports="3000,3001,5700,6700", timeout=0.5, token="secret")
    )
    first, second = results[0], results[1]
    assert first["ok"] is True and first["online"] is True
    assert second["ok"] is False
    assert "Token" in second["reason"] and "403" in second["reason"]
    assert all(
        headers and headers.get("Authorization") == "Bearer secret"
        for _, headers in RecordingClient.calls
    )


def test_platform_probe_http_and_login_info_send_token(monkeypatch) -> None:
    routes = {
        "http://napcat:3000/get_status": _bearer_route(
            {"status": "ok", "retcode": 0, "data": {"online": True, "good": True}}
        ),
        "http://napcat:3000/get_login_info": _bearer_route(
            {"status": "ok", "retcode": 0, "data": {"user_id": 12345, "nickname": "n"}}
        ),
    }
    _patch_client(monkeypatch, routes)
    probe = PlatformProbe(
        context=FakeContext(),
        platform_id="aiocqhttp",
        http_status_url="http://napcat:3000/get_status",
        http_token="secret",
        check_login_info=True,
    )
    result = asyncio.run(probe.probe())
    assert result.ok is True and result.method == "http"
    assert len(RecordingClient.calls) == 2
    assert all(
        (headers or {}).get("Authorization") == "Bearer secret"
        for _, headers in RecordingClient.calls
    )


def test_platform_probe_403_explains_token_failure(monkeypatch) -> None:
    routes = {"http://napcat:3000/get_status": FakeResponse(403, {})}
    _patch_client(monkeypatch, routes)
    probe = PlatformProbe(
        context=FakeContext(),
        platform_id="aiocqhttp",
        http_status_url="http://napcat:3000/get_status",
    )
    result = asyncio.run(probe.probe())
    assert result.ok is False
    assert "403" in result.reason and "http_token" in result.reason


def test_group_watcher_sends_token(monkeypatch) -> None:
    routes = {
        "http://napcat:3000/get_group_list": _bearer_route(
            {"status": "ok", "retcode": 0, "data": [{"group_id": 10001}]}
        ),
        "http://napcat:3000/get_login_info": _bearer_route(
            {"status": "ok", "retcode": 0, "data": {"user_id": 12345}}
        ),
        "http://napcat:3000/get_group_member_info": _bearer_route(
            {"status": "ok", "retcode": 0, "data": {"shutdown_time": 0}}
        ),
    }
    _patch_client(monkeypatch, routes)
    watcher = GroupEventWatcher(
        "http://napcat:3000/get_status",
        ["10001"],
        token="Bearer secret",
    )
    events = asyncio.run(watcher.check(now=100.0))
    assert events == []
    assert len(RecordingClient.calls) == 3
    assert all(
        (headers or {}).get("Authorization") == "Bearer secret"
        for _, headers in RecordingClient.calls
    )


def test_plugin_reads_http_token_and_passes_to_detect(tmp_path, monkeypatch) -> None:
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {"http_status_url": "http://napcat:3000/get_status", "http_token": "cfg-token"},
    )
    assert p.probe.http_token == "cfg-token"

    captured: dict = {}

    async def fake_detect(*args, **kwargs):  # noqa: ARG001
        captured.update(kwargs)
        return []

    monkeypatch.setattr(web_mod, "detect_onebot_http_api", fake_detect)
    asyncio.run(p._dashboard_action({"action": "detect_http", "token": "ui-token"}))
    assert captured["token"] == "ui-token"
    asyncio.run(p._dashboard_action({"action": "detect_http"}))
    assert captured["token"] == "cfg-token"
