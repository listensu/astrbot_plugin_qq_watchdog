"""更多通知渠道测试：企业微信、钉钉、Bark、Server酱、Telegram + 看板渠道面板。"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

from astrbot.api.star import StarTools
from astrbot_plugin_qq_watchdog import web_mixin as web_mixin_mod
from astrbot_plugin_qq_watchdog.main import QQWatchdogPlugin
from astrbot_plugin_qq_watchdog.notifiers import (
    BarkNotifier,
    DingTalkNotifier,
    ServerChanNotifier,
    TelegramNotifier,
    WeComNotifier,
)
from astrbot_plugin_qq_watchdog.utils import normalize_channel_name

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

ROOT = Path(__file__).resolve().parents[1]


class FakeContext:
    async def get_locale(self, umo=None) -> str:  # noqa: ARG002
        return "zh-CN"

    def get_platform_inst(self, platform_id):  # noqa: ARG002
        return None


class FakeConfig(dict):
    def save_config(self) -> None:
        self["_saved"] = True


def make_plugin(tmp_path, monkeypatch, cfg: dict) -> QQWatchdogPlugin:
    monkeypatch.setattr(
        StarTools, "get_data_dir", classmethod(lambda cls, n=None: tmp_path)
    )
    return QQWatchdogPlugin(FakeContext(), config=FakeConfig(cfg))


def test_wecom_and_dingtalk_payloads() -> None:
    wecom = WeComNotifier("https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=abc")
    assert wecom.name == "wecom"
    url, body, headers = wecom.build_request("T", "B", now=1)
    assert url == "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=abc"
    assert body == {"msgtype": "text", "text": {"content": "T\nB"}}
    assert headers["Content-Type"] == "application/json"

    ding = DingTalkNotifier(
        "https://oapi.dingtalk.com/robot/send?access_token=x", secret="SECdemo"
    )
    assert ding.name == "dingtalk"
    url, body, _ = ding.build_request("T", "B", now=1700000000)
    assert "timestamp=1700000000" in url
    assert "&sign=" in url
    assert body == {"msgtype": "text", "text": {"content": "T\nB"}}


def test_bark_payload_and_endpoint() -> None:
    bark = BarkNotifier("devkey", server="https://api.day.app/")
    assert bark.name == "bark"
    assert bark.url == "https://api.day.app/push"
    assert BarkNotifier.endpoint("https://bark.example.com/push") == (
        "https://bark.example.com/push"
    )
    url, body, _ = bark.build_request("T", "B", now=1)
    assert url == "https://api.day.app/push"
    assert body == {"title": "T", "body": "B", "device_key": "devkey"}


def test_serverchan_endpoint_and_form_payload() -> None:
    turbo = ServerChanNotifier("SCT123")
    assert turbo.name == "serverchan"
    assert turbo.url == "https://sctapi.ftqq.com/SCT123.send"
    url, body, headers = turbo.build_request("T", "B", now=1)
    assert url == "https://sctapi.ftqq.com/SCT123.send"
    assert body == {"title": "T", "desp": "B"}
    assert "x-www-form-urlencoded" in headers["Content-Type"]

    s3 = ServerChanNotifier("sctp12345tABC")
    assert s3.url == "https://12345.push.ft07.com/send/sctp12345tABC.send"


def test_telegram_payload_and_api_base() -> None:
    tg = TelegramNotifier("123:abc", "-100999", api_base="https://tg.example.com/")
    assert tg.name == "telegram"
    assert tg.url == "https://tg.example.com/bot123:abc/sendMessage"
    url, body, _ = tg.build_request("T", "B", now=1)
    assert url == "https://tg.example.com/bot123:abc/sendMessage"
    assert body == {
        "text": "T\nB",
        "disable_web_page_preview": True,
        "chat_id": "-100999",
    }


def test_flat_config_builds_extra_notifiers(tmp_path, monkeypatch) -> None:
    cfg = {
        "wecom_enable": True,
        "wecom_url": "https://wecom.test/send?key=1",
        "dingtalk_enable": True,
        "dingtalk_url": "https://ding.test/robot/send?access_token=2",
        "dingtalk_secret": "SECx",
        "bark_enable": True,
        "bark_server": "https://api.day.app",
        "bark_key": "bk",
        "serverchan_enable": True,
        "serverchan_sendkey": "SCTkey",
        "telegram_enable": True,
        "telegram_bot_token": "123:abc",
        "telegram_chat_id": "999",
        "telegram_api_base": "https://tg.test",
        "channel_order": ["wecom", "dingtalk", "bark", "serverchan", "telegram"],
    }
    p = make_plugin(tmp_path, monkeypatch, cfg)
    ns = p._build_notifiers()
    assert [n.name for n in ns] == [
        "wecom",
        "dingtalk",
        "bark",
        "serverchan",
        "telegram",
    ]
    assert isinstance(ns[0], WeComNotifier)
    assert isinstance(ns[1], DingTalkNotifier)
    assert isinstance(ns[2], BarkNotifier)
    assert isinstance(ns[3], ServerChanNotifier)
    assert isinstance(ns[4], TelegramNotifier)
    assert ns[4].url == "https://tg.test/bot123:abc/sendMessage"
    assert p._channels_config_warnings() == []


def test_incomplete_extra_channels_warn_and_skip(tmp_path, monkeypatch) -> None:
    cfg = {
        "wecom_enable": True,
        "dingtalk_enable": True,
        "bark_enable": True,
        "serverchan_enable": True,
        "telegram_enable": True,
        "channel_order": ["wecom", "dingtalk", "bark", "serverchan", "telegram"],
    }
    p = make_plugin(tmp_path, monkeypatch, cfg)
    assert p._build_notifiers() == []
    problems = "；".join(p._channels_config_warnings())
    for keyword in ("企业微信", "钉钉", "Bark", "Server酱", "Bot Token", "Chat ID"):
        assert keyword in problems
    # 单渠道过滤同样跳过未配置渠道
    assert p._build_notifiers("wecom") == []
    assert p._build_notifiers("telegram") == []


def test_channel_aliases() -> None:
    assert normalize_channel_name("企业微信") == "wecom"
    assert normalize_channel_name("钉钉") == "dingtalk"
    assert normalize_channel_name("BARK") == "bark"
    assert normalize_channel_name("Server酱") == "serverchan"
    assert normalize_channel_name("TG") == "telegram"
    assert normalize_channel_name("mail") == "email"


def test_settings_payload_contains_extra_channels(tmp_path, monkeypatch) -> None:
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {
            "bark_enable": True,
            "bark_key": "secret-key",
            "telegram_enable": True,
            "telegram_bot_token": "123:secret",
            "telegram_chat_id": "999",
        },
    )
    payload = p._settings_payload()
    items = payload["schema"]
    for key in (
        "wecom_enable",
        "wecom_url",
        "dingtalk_enable",
        "dingtalk_url",
        "dingtalk_secret",
        "bark_enable",
        "bark_server",
        "bark_key",
        "serverchan_enable",
        "serverchan_sendkey",
        "telegram_enable",
        "telegram_bot_token",
        "telegram_chat_id",
        "telegram_api_base",
    ):
        assert key in items, key
    assert items["bark_key"]["secret"] is True
    assert items["telegram_bot_token"]["secret"] is True
    assert payload["config"]["bark_key"] == ""
    assert payload["config"]["telegram_bot_token"] == ""
    assert payload["secret_set"]["bark_key"] is True
    assert payload["secret_set"]["telegram_bot_token"] is True
    assert payload["schema"]["channel_order"]["options"][-5:] == [
        "wecom",
        "dingtalk",
        "bark",
        "serverchan",
        "telegram",
    ]


def test_schema_and_i18n_channel_keys_aligned() -> None:
    schema = json.loads((ROOT / "_conf_schema.json").read_text(encoding="utf-8-sig"))
    zh = json.loads(
        (ROOT / ".astrbot-plugin" / "i18n" / "zh-CN.json").read_text(
            encoding="utf-8-sig"
        )
    )["config"]
    en = json.loads(
        (ROOT / ".astrbot-plugin" / "i18n" / "en-US.json").read_text(
            encoding="utf-8-sig"
        )
    )["config"]
    assert set(schema) == set(zh) == set(en)
    for key in ("channel_order", "escalate_channels"):
        options = schema[key]["options"]
        assert len(zh[key]["labels"]) == len(options)
        assert len(en[key]["labels"]) == len(options)
        assert options[-5:] == [
            "wecom",
            "dingtalk",
            "bark",
            "serverchan",
            "telegram",
        ]


class FakeDispatchResult:
    def __init__(self, ok: bool) -> None:
        self.ok = ok
        self.delivered = ["wecom"] if ok else []
        self.failed = [] if ok else ["wecom"]
        self.skipped: list[str] = []


def test_dashboard_channel_details_and_test_channel(tmp_path, monkeypatch) -> None:
    cfg = {
        "wecom_enable": True,
        "wecom_url": "https://wecom.test/send?key=1",
        "channel_order": ["wecom"],
    }
    p = make_plugin(tmp_path, monkeypatch, cfg)
    payload = p._dashboard_payload()
    details = {item["key"]: item for item in payload["channel_details"]}
    assert set(details) == {
        "platform",
        "email",
        "webhook",
        "wecom",
        "dingtalk",
        "bark",
        "serverchan",
        "telegram",
    }
    assert details["wecom"]["enabled"] is True
    assert details["wecom"]["configured"] is True
    assert details["wecom"]["issues"] == []
    assert details["email"]["enabled"] is False
    assert payload["channel_warnings"] == []
    assert payload["channels"] == ["wecom"]

    async def fake_render(event, umo=None):  # noqa: ARG001
        return "T", "B"

    monkeypatch.setattr(p, "_render_alert", fake_render)

    async def fake_dispatch(notifiers, title, text, **kwargs):  # noqa: ARG001
        return FakeDispatchResult(ok=True)

    monkeypatch.setattr(web_mixin_mod, "dispatch", fake_dispatch)
    res = asyncio.run(
        p._dashboard_action({"action": "test_channel", "channel": "wecom"})
    )
    assert res["ok"] is True
    assert res["delivered"] is True
    assert res["channel"] == "wecom"
    after = {item["key"]: item for item in p._dashboard_payload()["channel_details"]}
    assert after["wecom"]["last_test"]["ok"] is True
    assert after["wecom"]["last_test"]["ts"] > 0

    async def fake_fail(notifiers, title, text, **kwargs):  # noqa: ARG001
        return FakeDispatchResult(ok=False)

    monkeypatch.setattr(web_mixin_mod, "dispatch", fake_fail)
    res_fail = asyncio.run(
        p._dashboard_action({"action": "test_channel", "channel": "wecom"})
    )
    assert res_fail["ok"] is True
    assert res_fail["delivered"] is False
    after_fail = {
        item["key"]: item for item in p._dashboard_payload()["channel_details"]
    }
    assert after_fail["wecom"]["last_test"]["ok"] is False

    # 未启用渠道与未知渠道
    res_off = asyncio.run(
        p._dashboard_action({"action": "test_channel", "channel": "email"})
    )
    assert res_off["ok"] is False
    res_bad = asyncio.run(
        p._dashboard_action({"action": "test_channel", "channel": "nope"})
    )
    assert res_bad["ok"] is False
