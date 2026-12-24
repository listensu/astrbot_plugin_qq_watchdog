"""看板「自动检测 OneBot HTTP API」测试（v1.4.0）。"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from astrbot.api.star import StarTools  # noqa: E402
from astrbot_plugin_qq_watchdog import probe as probe_mod  # noqa: E402
from astrbot_plugin_qq_watchdog import web_mixin as web_mod  # noqa: E402
from astrbot_plugin_qq_watchdog.main import QQWatchdogPlugin  # noqa: E402
from astrbot_plugin_qq_watchdog.probe import (  # noqa: E402
    DEFAULT_DETECT_HOSTS,
    DEFAULT_ONEBOT_HTTP_PORTS,
    _parse_hosts,
    _parse_ports,
    detect_onebot_http_api,
)


class FakeMeta:
    def __init__(self, pid: str, name: str) -> None:
        self.id = pid
        self.name = name


class FakeInst:
    def __init__(self, pid: str = "绘图", name: str = "aiocqhttp") -> None:
        self._meta = FakeMeta(pid, name)

    def meta(self) -> FakeMeta:
        return self._meta

    def get_client(self):
        return self


class FakeContext:
    def __init__(self, insts: list | None = None) -> None:
        self.platform_manager = type(
            "PM", (), {"platform_insts": insts or [FakeInst()]}
        )()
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


class FakeResponse:
    def __init__(self, status_code: int = 200, payload=None, bad_json: bool = False):
        self.status_code = status_code
        self._payload = payload
        self._bad_json = bad_json

    def json(self):
        if self._bad_json:
            raise ValueError("not json")
        return self._payload


class FakeAsyncClient:
    def __init__(self, routes: dict):
        self.routes = routes

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args) -> bool:  # noqa: ANN002
        return False

    async def get(self, url: str):
        result = self.routes.get(url)
        if isinstance(result, Exception):
            raise result
        if result is None:
            raise ConnectionError("connection refused")
        return result


def make_plugin(tmp_path, monkeypatch, cfg: dict | None = None) -> QQWatchdogPlugin:
    monkeypatch.setattr(
        StarTools, "get_data_dir", classmethod(lambda cls, n=None: tmp_path)
    )
    return QQWatchdogPlugin(FakeContext(), config=FakeConfig(cfg or {}))


def _patch_httpx(monkeypatch, routes: dict) -> None:
    monkeypatch.setattr(
        probe_mod.httpx,
        "AsyncClient",
        lambda *args, **kwargs: FakeAsyncClient(routes),  # noqa: ARG005
    )


def test_parse_ports_defaults_and_sanitize() -> None:
    assert list(DEFAULT_ONEBOT_HTTP_PORTS) == [3000, 3001, 5700, 6700]
    assert _parse_ports(None) == [3000, 3001, 5700, 6700]
    assert _parse_ports("3000, bad, 70000, 3000, 5700") == [3000, 5700]
    assert _parse_ports("x") == [3000, 3001, 5700, 6700]


def test_parse_hosts_defaults_container_and_cleanup() -> None:
    """自动检测默认扫描本机回环与容器常见服务名；显式传 host/hosts 可覆盖。"""
    assert list(DEFAULT_DETECT_HOSTS) == ["127.0.0.1", "napcat", "host.docker.internal"]
    assert _parse_hosts() == ["127.0.0.1", "napcat", "host.docker.internal"]
    assert _parse_hosts(host="127.0.0.1") == ["127.0.0.1"]
    assert _parse_hosts(hosts=["127.0.0.1", "napcat", "127.0.0.1"]) == [
        "127.0.0.1",
        "napcat",
    ]
    assert _parse_hosts(hosts="napcat, host.docker.internal") == [
        "napcat",
        "host.docker.internal",
    ]
    assert _parse_hosts(hosts="http://napcat/get_status") == ["napcat"]
    assert _parse_hosts(hosts=" , ") == ["127.0.0.1"]
    assert _parse_hosts(hosts=123) == ["127.0.0.1"]


def test_detect_onebot_http_api_scan_container_hosts(monkeypatch) -> None:
    """容器场景：本机回环没有时，自动探测 napcat 服务名的 OneBot HTTP API。"""
    routes = {
        "http://napcat:3000/get_status": FakeResponse(
            200, {"status": "ok", "retcode": 0, "data": {"online": True, "good": True}}
        ),
    }
    _patch_httpx(monkeypatch, routes)
    results = asyncio.run(detect_onebot_http_api(ports=[3000], timeout=0.3))
    assert [item["host"] for item in results] == [
        "127.0.0.1",
        "napcat",
        "host.docker.internal",
    ]
    assert [item["ok"] for item in results] == [False, True, False]
    found = results[1]
    assert found["host"] == "napcat"
    assert found["port"] == 3000
    assert found["url"] == "http://napcat:3000/get_status"
    assert found["online"] is True

    explicit = asyncio.run(
        detect_onebot_http_api(host="127.0.0.1", ports=[3000], timeout=0.3)
    )
    assert [item["host"] for item in explicit] == ["127.0.0.1"]
    custom = asyncio.run(
        detect_onebot_http_api(hosts=["napcat"], ports=[3000], timeout=0.3)
    )
    assert [item["host"] for item in custom] == ["napcat"]


def test_detect_onebot_http_api_finds_online_and_offline(monkeypatch) -> None:
    routes = {
        "http://127.0.0.1:3000/get_status": FakeResponse(
            200, {"status": "ok", "retcode": 0, "data": {"online": True, "good": True}}
        ),
        "http://127.0.0.1:3001/get_status": FakeResponse(
            200,
            {"status": "ok", "retcode": 0, "data": {"online": False, "good": True}},
        ),
        "http://127.0.0.1:5700/get_status": FakeResponse(404, {}),
        "http://127.0.0.1:6700/get_status": ConnectionError("refused"),
    }
    _patch_httpx(monkeypatch, routes)
    results = asyncio.run(
        detect_onebot_http_api(
            host="127.0.0.1", ports="3000,3001,5700,6700", timeout=0.5
        )
    )
    assert [item["port"] for item in results] == [3000, 3001, 5700, 6700]
    first, second, third, fourth = results
    assert first["ok"] is True and first["online"] is True
    assert first["status"] == "online"
    assert first["url"] == "http://127.0.0.1:3000/get_status"
    assert first["reason"] == ""
    assert second["ok"] is True and second["online"] is False
    assert second["status"] == "offline"
    assert third["ok"] is False and third["reason"] == "HTTP 404"
    assert fourth["ok"] is False
    assert fourth["reason"] == "不可达（ConnectionError）"


def test_detect_onebot_http_api_rejects_non_onebot(monkeypatch) -> None:
    routes = {
        "http://127.0.0.1:3000/get_status": FakeResponse(200, bad_json=True),
        "http://127.0.0.1:3001/get_status": FakeResponse(200, {"hello": "world"}),
    }
    _patch_httpx(monkeypatch, routes)
    results = asyncio.run(
        detect_onebot_http_api(host="127.0.0.1", ports=[3000, 3001], timeout=0.4)
    )
    assert [item["ok"] for item in results] == [False, False]
    assert "非 JSON" in results[0]["reason"]
    assert "OneBot" in results[1]["reason"]


def test_dashboard_action_detect_http(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    candidates = [
        {
            "port": 3000,
            "url": "http://127.0.0.1:3000/get_status",
            "ok": True,
            "online": True,
        },
        {
            "port": 3001,
            "url": "http://127.0.0.1:3001/get_status",
            "ok": False,
            "online": False,
        },
    ]

    async def fake_detect(*args, **kwargs):  # noqa: ARG001
        return candidates

    monkeypatch.setattr(web_mod, "detect_onebot_http_api", fake_detect)
    res = asyncio.run(p._dashboard_action({"action": "detect_http"}))
    assert res["ok"] is True and res["action"] == "detect_http"
    assert res["candidates"] == candidates
    assert res["available"] == [candidates[0]]

    async def boom(*args, **kwargs):  # noqa: ARG001
        raise RuntimeError("boom")

    monkeypatch.setattr(web_mod, "detect_onebot_http_api", boom)
    failed = asyncio.run(p._dashboard_action({"action": "detect_http"}))
    assert failed["ok"] is False and "boom" in failed["error"]
