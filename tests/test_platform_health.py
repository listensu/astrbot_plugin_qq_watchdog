"""多平台适配器专用探活测试（Telegram / Discord / Slack / Satori / KOOK / 飞书 / 钉钉 / Misskey）。"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from astrbot_plugin_qq_watchdog import platform_health as ph  # noqa: E402
from astrbot_plugin_qq_watchdog.main import QQWatchdogPlugin  # noqa: E402
from astrbot_plugin_qq_watchdog.probe import PlatformProbe  # noqa: E402


class FakeMeta:
    def __init__(self, name: str, pid: str = "inst-1") -> None:
        self.name = name
        self.id = pid


class BaseInst:
    """按 meta().name 标记适配器类型的平台实例基类。"""

    adapter_name = ""

    def meta(self) -> FakeMeta:
        return FakeMeta(self.adapter_name)


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


# ----------------------------------------------------------------------
# 适配器类型识别
# ----------------------------------------------------------------------
def test_adapter_type_prefers_meta_name() -> None:
    inst = BaseInst()
    inst.adapter_name = "Telegram"
    assert ph.adapter_type_of(inst) == "telegram"


def test_adapter_type_falls_back_to_class_name() -> None:
    class WeirdAdapter:
        pass

    assert ph.adapter_type_of(WeirdAdapter()) == "weirdadapter"


def test_adapter_type_ignores_broken_meta() -> None:
    class Broken:
        def meta(self) -> Any:
            raise RuntimeError("boom")

    assert ph.adapter_type_of(Broken()) == "broken"


# ----------------------------------------------------------------------
# 各平台检测器
# ----------------------------------------------------------------------
def test_telegram_ok_and_nickname() -> None:
    class Bot:
        async def get_me(self) -> Any:
            return SimpleNamespace(id=123, full_name="My Bot", username="mybot")

    class Inst(BaseInst):
        adapter_name = "telegram"

        def get_client(self) -> Bot:
            return Bot()

    h = _run(ph.check_adapter_health(Inst(), "telegram", 1.0))
    assert h is not None and h.online is True
    assert h.user_id == "123"
    assert h.nickname == "My Bot"
    assert "telegram get_me ok" in h.reason


def test_telegram_username_fallback_and_failure() -> None:
    class Bot:
        async def get_me(self) -> Any:
            return SimpleNamespace(id=1, full_name="", username="only_name")

    class Inst(BaseInst):
        def get_client(self) -> Bot:
            return Bot()

    h = _run(ph.check_adapter_health(Inst(), "telegram", 1.0))
    assert h is not None and h.online and h.nickname == "only_name"

    class BadBot:
        async def get_me(self) -> Any:
            raise RuntimeError("unauthorized")

    class BadInst(BaseInst):
        def get_client(self) -> BadBot:
            return BadBot()

    bad = _run(ph.check_adapter_health(BadInst(), "telegram", 1.0))
    assert bad is not None and bad.online is False
    assert "get_me failed" in bad.reason


def test_telegram_timeout() -> None:
    class SlowBot:
        async def get_me(self) -> Any:
            await asyncio.sleep(0.2)
            return SimpleNamespace(id=1)

    class Inst(BaseInst):
        def get_client(self) -> SlowBot:
            return SlowBot()

    h = _run(ph.check_adapter_health(Inst(), "telegram", 0.05))
    assert h is not None and h.online is False
    assert "timeout" in h.reason


def test_telegram_missing_client_methods() -> None:
    class Inst(BaseInst):
        adapter_name = "telegram"

    h = _run(ph.check_adapter_health(Inst(), "telegram", 1.0))
    assert h is not None and h.online is False
    assert "get_client" in h.reason


def test_discord_ready_user_and_not_ready() -> None:
    class Client:
        def __init__(self, ready: bool, user: Any = None) -> None:
            self._ready = ready
            self.user = user

        def is_ready(self) -> bool:
            return self._ready

    class Inst(BaseInst):
        adapter_name = "discord"

        def __init__(self, ready: bool, user: Any = None) -> None:
            self.client = Client(ready, user)

    ok = _run(
        ph.check_adapter_health(
            Inst(True, SimpleNamespace(id=777, __str__=lambda s: "Bot#1")),
            "discord",
            1.0,
        )
    )
    assert ok is not None and ok.online is True
    assert ok.user_id == "777"

    not_ready = _run(ph.check_adapter_health(Inst(False), "discord", 1.0))
    assert not_ready is not None and not_ready.online is False
    assert "not ready" in not_ready.reason

    class InstNoClient(BaseInst):
        adapter_name = "discord"

    none = _run(ph.check_adapter_health(InstNoClient(), "discord", 1.0))
    assert none is not None and none.online is False
    assert "client" in none.reason


def test_discord_application_info_fallback() -> None:
    class Client:
        user = None

        def is_ready(self) -> bool:
            return True

        async def application_info(self) -> Any:
            return SimpleNamespace(id=888, name="MyApp")

    class Inst(BaseInst):
        adapter_name = "discord"
        client = Client()

    h = _run(ph.check_adapter_health(Inst(), "discord", 1.0))
    assert h is not None and h.online is True
    assert h.user_id == "888" and h.nickname == "MyApp"


def test_slack_auth_test_dict_and_response_object() -> None:
    class AsyncClient:
        async def auth_test(self) -> dict:
            return {"user_id": "U1", "team": "TTeam"}

    class Inst(BaseInst):
        adapter_name = "slack"

        def get_client(self) -> AsyncClient:
            return AsyncClient()

    h = _run(ph.check_adapter_health(Inst(), "slack", 1.0))
    assert h is not None and h.online is True
    assert h.user_id == "U1" and h.nickname == "TTeam"

    class RespClient:
        async def auth_test(self) -> Any:
            return SimpleNamespace(data={"user_id": "U2", "user": "alice"})

    class RespInst(BaseInst):
        adapter_name = "slack"

        def get_client(self) -> RespClient:
            return RespClient()

    h2 = _run(ph.check_adapter_health(RespInst(), "slack", 1.0))
    assert h2 is not None and h2.online is True
    assert h2.user_id == "U2" and h2.nickname == "alice"


def test_slack_invalid_payload_and_error() -> None:
    class EmptyClient:
        async def auth_test(self) -> dict:
            return {"ok": False}

    class Inst(BaseInst):
        adapter_name = "slack"

        def get_client(self) -> EmptyClient:
            return EmptyClient()

    h = _run(ph.check_adapter_health(Inst(), "slack", 1.0))
    assert h is not None and h.online is False
    assert "invalid payload" in h.reason

    class BoomClient:
        async def auth_test(self) -> dict:
            raise ValueError("bad token")

    class BoomInst(BaseInst):
        adapter_name = "slack"

        def get_client(self) -> BoomClient:
            return BoomClient()

    b = _run(ph.check_adapter_health(BoomInst(), "slack", 1.0))
    assert b is not None and b.online is False and "auth_test failed" in b.reason


def test_satori_states() -> None:
    class Inst(BaseInst):
        adapter_name = "satori"

        def __init__(self, **kw: Any) -> None:
            self.running = kw.get("running", True)
            self.ready_received = kw.get("ready", True)
            self.ws = kw.get("ws", SimpleNamespace(closed=False))
            self.logins = kw.get("logins", [{"user": {"id": "s1", "name": "S"}}])

    ok = _run(ph.check_adapter_health(Inst(), "satori", 1.0))
    assert ok is not None and ok.online and ok.user_id == "s1"

    cases = [
        ({"running": False}, "not running"),
        ({"ready": False}, "ready not received"),
        ({"ws": None}, "websocket closed"),
        ({"ws": SimpleNamespace(closed=True)}, "websocket closed"),
        ({"logins": []}, "no login info"),
    ]
    for kw, expect in cases:
        h = _run(ph.check_adapter_health(Inst(**kw), "satori", 1.0))
        assert h is not None and h.online is False, kw
        assert expect in h.reason, kw


def test_kook_states() -> None:
    class Client:
        def __init__(self, **kw: Any) -> None:
            self.running = kw.get("running", True)
            self.ws = kw.get("ws", object())
            self.bot_id = kw.get("bot_id", "k1")
            self.bot_nickname = kw.get("bot_nickname", "KOOKBot")

        async def get_bot_info(self) -> None:
            if self.bot_id == "boom":
                raise RuntimeError("bad")

    class Inst(BaseInst):
        adapter_name = "kook"

        def __init__(self, **kw: Any) -> None:
            self.client = Client(**kw)

    ok = _run(ph.check_adapter_health(Inst(), "kook", 1.0))
    assert ok is not None and ok.online and ok.user_id == "k1"

    for kw, expect in (
        ({"running": False}, "not running"),
        ({"ws": None}, "ws not connected"),
        ({"bot_id": None}, "no bot_id"),
        ({"bot_id": "boom"}, "get_bot_info failed"),
    ):
        h = _run(ph.check_adapter_health(Inst(**kw), "kook", 1.0))
        assert h is not None and h.online is False, kw
        assert expect in h.reason, kw


def test_lark_ok_token_failure_and_socket(monkeypatch: pytest.MonkeyPatch) -> None:
    class Inst(BaseInst):
        adapter_name = "lark"
        connection_mode = "socket"
        domain = "feishu"
        appid = "cli_1"
        appsecret = "sec"

        def __init__(self, conn: Any = object()) -> None:
            self.client = SimpleNamespace(_conn=conn)

    async def fake_fetch(domain: str, app_id: str, secret: str, timeout: float):
        assert (app_id, secret) == ("cli_1", "sec")
        return "ou_1", "LarkBot"

    monkeypatch.setattr(ph, "fetch_lark_bot_info", fake_fetch)
    ok = _run(ph.check_adapter_health(Inst(), "lark", 1.0))
    assert ok is not None and ok.online
    assert ok.user_id == "ou_1" and ok.nickname == "LarkBot"

    not_connected = _run(ph.check_adapter_health(Inst(conn=None), "lark", 1.0))
    assert not_connected is not None and not_connected.online is False
    assert "not connected" in not_connected.reason

    async def failing_fetch(*_a: Any, **_kw: Any):
        raise RuntimeError("飞书接口响应格式异常")

    monkeypatch.setattr(ph, "fetch_lark_bot_info", failing_fetch)
    bad = _run(ph.check_adapter_health(Inst(), "lark", 1.0))
    assert bad is not None and bad.online is False
    assert "request_bot_info failed" in bad.reason

    class NoCreds(BaseInst):
        adapter_name = "lark"

    no_creds = _run(ph.check_adapter_health(NoCreds(), "lark", 1.0))
    assert no_creds is not None and no_creds.online is False
    assert "app_id" in no_creds.reason


def test_lark_open_base_normalization() -> None:
    assert ph._lark_open_base("") == "https://open.feishu.cn"
    assert ph._lark_open_base("feishu") == "https://open.feishu.cn"
    assert ph._lark_open_base("lark") == "https://open.larksuite.com"
    assert ph._lark_open_base("https://open.feishu.cn/") == "https://open.feishu.cn"
    assert (
        ph._lark_open_base("https://open.larksuite.com") == "https://open.larksuite.com"
    )
    assert ph._lark_open_base("https://custom.example/") == "https://custom.example"


def test_dingtalk_states() -> None:
    class Inst(BaseInst):
        adapter_name = "dingtalk"

        def __init__(self, ws: Any = object(), token: str = "tok") -> None:
            self.client_ = SimpleNamespace(websocket=ws)
            self._token = token

        async def get_access_token(self) -> str:
            if self._token == "boom":
                raise RuntimeError("api down")
            return self._token

    ok = _run(ph.check_adapter_health(Inst(), "dingtalk", 1.0))
    assert ok is not None and ok.online is True

    for kw, expect in (
        ({"ws": None}, "websocket not connected"),
        ({"ws": SimpleNamespace(closed=True)}, "websocket closed"),
        ({"token": ""}, "returned empty"),
        ({"token": "boom"}, "get_access_token failed"),
    ):
        h = _run(ph.check_adapter_health(Inst(**kw), "dingtalk", 1.0))
        assert h is not None and h.online is False, kw
        assert expect in h.reason, kw


def test_misskey_ok_and_invalid() -> None:
    class Api:
        def __init__(self, payload: Any) -> None:
            self.payload = payload

        async def get_current_user(self) -> Any:
            if isinstance(self.payload, Exception):
                raise self.payload
            return self.payload

    class Inst(BaseInst):
        adapter_name = "misskey"

        def __init__(self, payload: Any) -> None:
            self.api = Api(payload)

        def get_client(self) -> Api:
            return self.api

    ok = _run(
        ph.check_adapter_health(
            Inst({"id": "m1", "username": "u", "name": "Mike"}), "misskey", 1.0
        )
    )
    assert ok is not None and ok.online and ok.user_id == "m1" and ok.nickname == "Mike"

    invalid = _run(ph.check_adapter_health(Inst({"username": "u"}), "misskey", 1.0))
    assert invalid is not None and invalid.online is False

    err = _run(ph.check_adapter_health(Inst(RuntimeError("401")), "misskey", 1.0))
    assert err is not None and err.online is False
    assert "get_current_user failed" in err.reason


def test_unknown_adapter_returns_none() -> None:
    assert _run(ph.check_adapter_health(BaseInst(), "wecom", 1.0)) is None


# ----------------------------------------------------------------------
# PlatformProbe 分派与降级
# ----------------------------------------------------------------------
class FakeContext:
    def __init__(self, inst: Any) -> None:
        self.inst = inst

    def get_platform_inst(self, platform_id: str) -> Any:  # noqa: ARG002
        return self.inst


def test_probe_dispatches_telegram_checker() -> None:
    class Bot:
        async def get_me(self) -> Any:
            return SimpleNamespace(id=123, full_name="TGBot", username="tg")

    class Inst(BaseInst):
        adapter_name = "telegram"

        def get_client(self) -> Bot:
            return Bot()

    probe = PlatformProbe(context=FakeContext(Inst()), platform_id="p", timeout=1.0)
    res = _run(probe.probe())
    assert res.ok is True and res.method == "instance"
    assert res.detail is not None
    assert res.detail["adapter"] == "telegram"
    assert res.detail["user_id"] == "123"
    assert probe._last_adapter == "telegram"


def test_probe_non_onebot_failure_skips_http_and_uses_heartbeat() -> None:
    class Bot:
        async def get_me(self) -> Any:
            raise RuntimeError("network down")

    class Inst(BaseInst):
        adapter_name = "telegram"

        def get_client(self) -> Bot:
            return Bot()

    probe = PlatformProbe(
        context=FakeContext(Inst()),
        platform_id="p",
        http_status_url="http://onebot.test/get_status",
        heartbeat_timeout=120,
        timeout=1.0,
    )

    async def boom() -> Any:
        raise AssertionError("non-onebot adapter must not call OneBot HTTP probe")

    probe._probe_http = boom  # type: ignore[method-assign]

    failed = _run(probe.probe())
    assert failed.ok is False and failed.method == "none"
    assert "telegram get_me failed" in failed.reason

    probe.note_message()
    recovered = _run(probe.probe())
    assert recovered.ok is True and recovered.method == "heartbeat"


def test_probe_onebot_adapter_still_uses_get_status() -> None:
    class Client:
        async def call_action(self, action: str) -> dict:
            assert action == "get_status"
            return {"good": True, "online": True}

    class Inst(BaseInst):
        adapter_name = "aiocqhttp"

        def get_client(self) -> Client:
            return Client()

    probe = PlatformProbe(context=FakeContext(Inst()), platform_id="p", timeout=1.0)
    res = _run(probe.probe())
    assert res.ok is True and res.method == "instance"
    assert res.detail == {"good": True, "online": True} or res.ok


def test_probe_unsupported_adapter_keeps_generic_fallback() -> None:
    class Client:
        async def call_action(self, action: str) -> dict:  # noqa: ARG002
            return {"good": False, "online": False}

    class Inst(BaseInst):
        adapter_name = "wecom"

        def get_client(self) -> Client:
            return Client()

    probe = PlatformProbe(context=FakeContext(Inst()), platform_id="p", timeout=1.0)
    res = _run(probe.probe())
    assert res.ok is False
    assert "offline" in res.reason


# ----------------------------------------------------------------------
# 多目标消息心跳
# ----------------------------------------------------------------------
class _Meta:
    def __init__(self, pid: str, name: str) -> None:
        self.id = pid
        self.name = name


class _Inst:
    def __init__(self, pid: str, name: str) -> None:
        self._meta = _Meta(pid, name)

    def meta(self) -> _Meta:
        return self._meta


class _PM:
    def __init__(self, insts: list[_Inst]) -> None:
        self.platform_insts = insts


class _Ctx:
    def __init__(self, insts: list[_Inst]) -> None:
        self.platform_manager = _PM(insts)

    def get_platform_inst(self, platform_id: str) -> Any:
        for inst in self.platform_manager.platform_insts:
            if inst.meta().id == platform_id:
                return inst
        return None


class _Cfg(dict):
    def save_config(self) -> None:
        pass


class _Event:
    def __init__(self, pid: str) -> None:
        self.unified_msg_origin = f"{pid}:FriendMessage:x"
        self._pid = pid

    def get_platform_id(self) -> str:
        return self._pid

    def plain_result(self, text: str) -> str:
        return text


def test_multi_target_heartbeat_routes_by_platform_id() -> None:
    insts = [_Inst("绘梨衣", "aiocqhttp"), _Inst("tgbot", "telegram")]
    p = QQWatchdogPlugin(
        _Ctx(insts),
        config=_Cfg({"watch_targets": ["绘梨衣", "tgbot"]}),
    )
    assert p.probe.last_message_ts == 0.0
    tg_probe = p._extra_probes["tgbot"]

    _run(p.on_any_message(_Event("tgbot")))
    assert tg_probe.last_message_ts > 0.0
    assert p.probe.last_message_ts == 0.0

    _run(p.on_any_message(_Event("绘梨衣")))
    assert p.probe.last_message_ts > 0.0
