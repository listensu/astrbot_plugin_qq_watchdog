"""看板设置导出/导入测试（不含密钥；导入经 schema 校验并保留未提供的密钥）。"""

from __future__ import annotations

import asyncio
import json

from astrbot.api.star import StarTools
from astrbot_plugin_qq_watchdog.main import QQWatchdogPlugin
from astrbot_plugin_qq_watchdog.web_mixin import (
    SETTINGS_EXPORT_KIND,
    SETTINGS_EXPORT_VERSION,
)


class FakeContext:
    def __init__(self) -> None:
        self.platform_manager = type("PM", (), {"platform_insts": []})()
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


def test_export_settings_excludes_secrets(tmp_path, monkeypatch) -> None:
    cfg = {
        "email_enable": True,
        "email_password": "super-secret-pass",
        "http_token": "secret-token",
        "wecom_url": "https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=abc",
        "probe_interval": 25,
        "channel_order": ["email", "webhook"],
    }
    p = make_plugin(tmp_path, monkeypatch, cfg)
    res = asyncio.run(p._dashboard_action({"action": "export_settings"}, username="u"))
    assert res["ok"] is True and res["action"] == "export_settings"
    data = res["export"]
    assert data["plugin"] == "astrbot_plugin_qq_watchdog"
    assert data["kind"] == SETTINGS_EXPORT_KIND
    assert data["version"] == SETTINGS_EXPORT_VERSION
    assert isinstance(data["exported_at"], float)
    assert "exported_at_text" in data
    values = data["settings"]
    assert values["probe_interval"] == 25
    assert values["email_enable"] is True
    assert values["channel_order"] == ["email", "webhook"]
    assert values["wecom_url"].endswith("key=abc")
    # 敏感字段名称列出但不含值
    assert "email_password" in data["excluded_secret_keys"]
    assert "http_token" in data["excluded_secret_keys"]
    assert res["excluded_secret_keys"] == data["excluded_secret_keys"]
    assert "email_password" not in values and "http_token" not in values
    assert "webhook_secret" not in values
    dumped = json.dumps(data, ensure_ascii=False)
    assert "super-secret-pass" not in dumped
    assert "secret-token" not in dumped
    # 未配置的非敏感项回退 schema 默认值
    assert "offline_threshold" in values


def test_export_settings_failure_message_localized(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    monkeypatch.setattr(
        p,
        "_export_settings_payload",
        lambda: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    zh = asyncio.run(p._dashboard_action({"action": "export_settings"}))
    en = asyncio.run(
        p._dashboard_action(
            {"action": "export_settings", "locale": "en-US"}, locale="en-US"
        )
    )
    assert zh["ok"] is False and zh["error"] == "导出失败：boom"
    assert en["ok"] is False and en["error"] == "export failed: boom"


def test_import_settings_roundtrip_preserves_and_updates(tmp_path, monkeypatch) -> None:
    src = make_plugin(
        tmp_path / "src",
        monkeypatch,
        {
            "probe_interval": 30,
            "alert_cooldown": 900,
            "email_enable": True,
            "channel_order": ["email", "webhook"],
            "email_password": "should-not-leak",
        },
    )
    exported = asyncio.run(src._dashboard_action({"action": "export_settings"}))[
        "export"
    ]

    dst = make_plugin(
        tmp_path / "dst",
        monkeypatch,
        {
            "probe_interval": 10,
            "email_enable": False,
            "email_password": "keep-pass",
            "http_token": "keep-token",
        },
    )
    res = asyncio.run(
        dst._dashboard_action(
            {"action": "import_settings", "settings": exported}, username="tester"
        )
    )
    assert res["ok"] is True and res["action"] == "import_settings"
    assert dst.config["probe_interval"] == 30
    assert dst.config["alert_cooldown"] == 900
    assert dst.config["email_enable"] is True
    assert dst.config["channel_order"] == ["email", "webhook"]
    # 导出文件不含密钥，导入后原密钥保持不动
    assert dst.config["email_password"] == "keep-pass"
    assert dst.config["http_token"] == "keep-token"
    assert res["imported_keys"] and "probe_interval" in res["imported_keys"]
    assert res["settings"]["config"]["probe_interval"] == 30
    assert isinstance(res["dashboard"], dict)
    assert res["dropped"] == {}
    assert dst.config["_saved"] is True


def test_import_settings_accepts_plain_object_and_secret_values(
    tmp_path, monkeypatch
) -> None:
    p = make_plugin(
        tmp_path, monkeypatch, {"email_password": "old", "http_token": "tok"}
    )
    # 直接传纯 settings 字典 + 显式提供新密钥
    res = asyncio.run(
        p._dashboard_action(
            {
                "action": "import_settings",
                "settings": {
                    "probe_interval": 15,
                    "email_password": "new-pass",
                    "http_token": "",
                    "unknown_key": 123,
                },
            }
        )
    )
    assert res["ok"] is True
    assert p.config["probe_interval"] == 15
    assert p.config["email_password"] == "new-pass"
    assert p.config["http_token"] == "tok"
    assert res["imported_keys"] == ["email_password", "probe_interval"]


def test_import_settings_errors(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    empty_zh = asyncio.run(
        p._dashboard_action({"action": "import_settings", "settings": "bad"})
    )
    assert empty_zh == {
        "ok": False,
        "action": "import_settings",
        "error": "导入内容格式错误：没有可导入的设置项",
    }
    empty_en = asyncio.run(
        p._dashboard_action(
            {"action": "import_settings", "settings": {"nope": 1}, "locale": "en-US"},
            locale="en-US",
        )
    )
    assert empty_en["ok"] is False
    assert "no matching settings" in empty_en["error"]

    bad_type = asyncio.run(
        p._dashboard_action(
            {"action": "import_settings", "settings": {"probe_interval": "abc"}}
        )
    )
    assert bad_type["ok"] is False
    assert bad_type["action"] == "import_settings"
    assert "需要数字" in bad_type["error"]

    # 仅提供空密钥视为无可导入项
    only_empty_secret = asyncio.run(
        p._dashboard_action(
            {"action": "import_settings", "settings": {"email_password": "  "}}
        )
    )
    assert only_empty_secret["ok"] is False


def test_extract_import_settings_accepts_export_under_export_key(
    tmp_path, monkeypatch
) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    extracted = p._extract_import_settings(
        {
            "export": {
                "plugin": "astrbot_plugin_qq_watchdog",
                "kind": SETTINGS_EXPORT_KIND,
                "version": 1,
                "settings": {"probe_interval": 12},
            }
        }
    )
    assert extracted == {"probe_interval": 12}
