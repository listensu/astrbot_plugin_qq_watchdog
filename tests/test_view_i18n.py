"""看板中英文界面测试：设置/看板接口按 locale 输出、视图文案与静态资源。"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

from astrbot.api import web as web_api
from astrbot.api.star import StarTools
from astrbot_plugin_qq_watchdog.main import QQWatchdogPlugin
from astrbot_plugin_qq_watchdog.utils import channel_label, is_english_locale
from astrbot_plugin_qq_watchdog.web_mixin import (
    _normalize_locale,
    _request_query_locale,
)

ROOT = Path(__file__).resolve().parents[1]
CJK = re.compile(r"[\u4e00-\u9fff]")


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


def _no_cjk(value) -> bool:
    if isinstance(value, str):
        return CJK.search(value) is None
    if isinstance(value, dict):
        return all(_no_cjk(v) for v in value.values())
    if isinstance(value, list):
        return all(_no_cjk(v) for v in value)
    return True


def _schema_no_cjk(schema: dict) -> bool:
    """英文 schema 检查：告警模板的默认正文属用户内容，允许保留中文默认值。"""
    for key, item in schema.items():
        for field, val in item.items():
            if field == "default" and key in ("alert_template", "recover_template"):
                continue
            if not _no_cjk(val):
                return False
    return True


def _schema_no_cjk(schema: dict) -> bool:
    """英文 schema 检查：告警模板的默认正文属用户内容，允许保留中文默认值。"""
    for key, item in schema.items():
        for field, val in item.items():
            if field == "default" and key in ("alert_template", "recover_template"):
                continue
            if not _no_cjk(val):
                return False
    return True


class FakeRequest:
    def __init__(self, method: str = "GET", query: dict | None = None, body=None):
        self.method = method
        self.username = "tester"
        self.query = query or {}
        self._body = body if body is not None else {}

    async def json(self, default=None):  # noqa: ARG002
        return self._body


def _json_body(resp) -> dict:
    return json.loads(resp.body.decode("utf-8"))


def test_locale_helpers() -> None:
    assert _normalize_locale("en-US") == "en-US"
    assert _normalize_locale("en_US") == "en-US"
    assert _normalize_locale("EN") == "en-US"
    assert _normalize_locale("zh-CN") == "zh-CN"
    assert _normalize_locale(None) == "zh-CN"
    assert _normalize_locale("fr-FR") == "zh-CN"
    assert is_english_locale("en-GB") is True
    assert is_english_locale("zh-CN") is False
    assert channel_label("email", "en-US") == "Email"
    assert channel_label("email") == "邮件"
    assert channel_label("unknown", "en-US") == "unknown"
    assert _request_query_locale(FakeRequest(query={"locale": "en-US"})) == "en-US"
    assert _request_query_locale(object()) == "zh-CN"


def test_settings_payload_english_vs_chinese(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch, {"http_token": "tok"})
    zh = p._settings_payload()
    en = p._settings_payload("en-US")
    assert (
        zh["schema"]["email_enable"]["description"]
        != (en["schema"]["email_enable"]["description"])
    )
    assert _schema_no_cjk(en["schema"]) is True
    assert zh["schema"]["http_token"]["placeholder"] == (
        "与协议端 HTTP 服务器 Token 保持一致；未启用鉴权留空"
    )
    assert en["schema"]["http_token"]["placeholder"].startswith("Same as the adapter")
    assert (
        en["schema"]["bark_key"]["placeholder"] == "Copy from the Bark app home screen"
    )
    assert en["schema"]["email_sender"]["placeholder"].startswith("Leave empty")
    # 未翻译的占位符（如 smtp.qq.com）原样保留
    assert en["schema"]["email_smtp_host"]["placeholder"] == "smtp.qq.com"
    assert en["config"] == zh["config"]
    assert en["secret_set"] == zh["secret_set"]


def test_dashboard_channel_details_english(tmp_path, monkeypatch) -> None:
    cfg = {"email_enable": True, "channel_order": ["email"]}
    p = make_plugin(tmp_path, monkeypatch, cfg)
    zh = p._dashboard_payload()
    en = p._dashboard_payload("en-US")
    zh_details = {item["key"]: item for item in zh["channel_details"]}
    en_details = {item["key"]: item for item in en["channel_details"]}
    assert zh_details["email"]["label"] == "邮件"
    assert en_details["email"]["label"] == "Email"
    assert any("未填 SMTP 服务器" in item for item in zh_details["email"]["issues"])
    assert any("SMTP server is empty" in item for item in en_details["email"]["issues"])
    assert _no_cjk(en_details["email"]["issues"]) is True
    assert all(_no_cjk(d["label"]) for d in en_details.values())


def test_test_channel_hint_english(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch, {"email_enable": False})
    zh = asyncio.run(
        p._dashboard_action({"action": "test_channel", "channel": "email"})
    )
    en = asyncio.run(
        p._dashboard_action(
            {"action": "test_channel", "channel": "email", "locale": "en-US"},
            locale="en-US",
        )
    )
    assert zh["ok"] is False and en["ok"] is False
    assert "该渠道未启用或配置不完整" in zh["error"]
    assert en["error"] == "channel disabled or configuration incomplete"


def test_save_settings_error_english(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch, {})
    bad_int = asyncio.run(p._save_settings({"probe_interval": "abc"}, locale="en-US"))
    assert bad_int == {"ok": False, "error": "setting probe_interval must be a number"}
    bad_list = asyncio.run(p._save_settings({"channel_order": 123}, locale="en-US"))
    assert bad_list["error"] == "setting channel_order must be a list"
    bad_opt = asyncio.run(p._save_settings({"webhook_type": "nope"}, locale="en-US"))
    assert bad_opt["error"].startswith("invalid value for setting webhook_type:")
    empty = asyncio.run(p._save_settings({}, locale="zh-CN"))
    assert empty == {"ok": False, "error": "没有可保存的设置项"}


def test_web_settings_route_accepts_locale_query(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch, {})
    monkeypatch.setattr(web_api, "request", FakeRequest("GET", {"locale": "en-US"}))
    data = _json_body(asyncio.run(p._web_settings()))
    assert data["schema"]["email_enable"]["description"].startswith("1. Email")
    assert _schema_no_cjk(data["schema"]) is True

    monkeypatch.setattr(web_api, "request", FakeRequest("GET", {}))
    zh = _json_body(asyncio.run(p._web_settings()))
    assert zh["schema"]["email_enable"]["description"].startswith("① 邮件")

    body = {"settings": {"probe_interval": 20}, "locale": "en-US"}
    monkeypatch.setattr(web_api, "request", FakeRequest("POST", {}, body))
    saved = _json_body(asyncio.run(p._web_settings()))
    assert saved["ok"] is True
    assert _schema_no_cjk(saved["settings"]["schema"]) is True
    assert p.config["probe_interval"] == 20

    monkeypatch.setattr(
        web_api, "request", FakeRequest("POST", {}, {"settings": "bad"})
    )
    bad = _json_body(asyncio.run(p._web_settings()))
    assert bad == {"ok": False, "error": "设置数据格式错误"}


def test_web_dashboard_route_accepts_locale(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch, {"email_enable": True, "enabled": False})
    monkeypatch.setattr(web_api, "request", FakeRequest("GET", {"locale": "en-US"}))
    data = _json_body(asyncio.run(p._web_dashboard()))
    details = {item["key"]: item for item in data["channel_details"]}
    assert details["email"]["label"] == "Email"
    assert _no_cjk(details["email"]["issues"]) is True

    body = {"action": "run_cycle", "locale": "en-US"}
    monkeypatch.setattr(web_api, "request", FakeRequest("POST", {}, body))
    res = _json_body(asyncio.run(p._web_dashboard()))
    assert res["ok"] is True
    run_details = {item["key"]: item for item in res["dashboard"]["channel_details"]}
    assert run_details["email"]["label"] == "Email"


def test_i18n_files_have_status_view_and_placeholders() -> None:
    base = ROOT / ".astrbot-plugin" / "i18n"
    zh = json.loads((base / "zh-CN.json").read_text(encoding="utf-8-sig"))
    en = json.loads((base / "en-US.json").read_text(encoding="utf-8-sig"))
    for data in (zh, en):
        view = data.get("views", {}).get("status", {})
        assert view.get("title")
        assert view.get("description")
        for key in ("email_sender", "bark_key", "http_token"):
            assert data["config"][key].get("placeholder")
    assert zh["views"]["status"]["title"] == "看门狗 · 状态看板"
    assert CJK.search(en["views"]["status"]["title"]) is None
    assert CJK.search(en["views"]["status"]["description"]) is None
    assert _no_cjk(en["config"]) is True
    # 中英文 config 键集合一致（漏翻译会被发现）
    assert set(zh["config"]) == set(en["config"])


def test_status_view_assets_split_and_linked() -> None:
    view_dir = ROOT / "views" / "status"
    html = (view_dir / "index.html").read_text(encoding="utf-8")
    css = (view_dir / "app.css").read_text(encoding="utf-8")
    js = (view_dir / "app.js").read_text(encoding="utf-8")
    assert '<link rel="stylesheet" href="app.css"' in html
    assert '<script src="app.js"></script>' in html
    assert "<style" not in html.lower()
    assert css.strip()
    assert "EN_TEXT" in js and "applyLocale" in js
    assert "getLocale" in js and "onContext" in js
    assert "locale: currentLocale" in js
    assert 'T("看门狗 · 状态看板")' in js
    # 页面文案不再以裸中文散落：EN_TEXT 词典必须覆盖静态标题与副标题
    for text in ("看门狗 · 状态看板", "监控目标", "通知渠道"):
        assert f'"{text}"' in js
