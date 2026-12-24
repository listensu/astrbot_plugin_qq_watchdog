"""1.4.6 后续更新特性测试：英文默认模板、渠道测试结果/趋势历史持久化、容器自动检测。"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from astrbot.api.star import StarTools
from astrbot_plugin_qq_watchdog import web_mixin as web_mod
from astrbot_plugin_qq_watchdog.main import QQWatchdogPlugin
from astrbot_plugin_qq_watchdog.sysinfo import HISTORY_FILENAME, SystemSampler
from astrbot_plugin_qq_watchdog.utils import prune_channel_tests


class FakeContext:
    def __init__(self, locale: str = "zh-CN") -> None:
        self.locale = locale
        self.platform_manager = type("PM", (), {"platform_insts": []})()
        self.registered_web_apis: list = []

    async def get_locale(self, umo=None) -> str:  # noqa: ARG002
        return self.locale

    def get_platform_inst(self, platform_id):  # noqa: ARG002
        return None

    def register_web_api(self, route, handler, methods, desc) -> None:
        self.registered_web_apis.append((route, handler, methods, desc))


class FakeConfig(dict):
    def save_config(self) -> None:
        self["_saved"] = True


def make_plugin(
    tmp_path,
    monkeypatch,
    cfg: dict | None = None,
    locale: str = "zh-CN",
) -> QQWatchdogPlugin:
    monkeypatch.setattr(
        StarTools, "get_data_dir", classmethod(lambda cls, n=None: tmp_path)
    )
    return QQWatchdogPlugin(FakeContext(locale), config=FakeConfig(cfg or {}))


# ----------------------------------------------------------------------
# 英文默认模板
# ----------------------------------------------------------------------
def test_english_default_templates_fallback(tmp_path, monkeypatch) -> None:
    """英文界面下模板仍等于 schema 中文默认值时，使用内置英文模板。"""
    p = make_plugin(tmp_path, monkeypatch, {}, locale="en-US")
    schema = p._conf_schema()
    p.config["alert_template"] = schema["alert_template"]["default"]
    p.config["recover_template"] = schema["recover_template"]["default"]

    title, body = asyncio.run(p._render_alert("offline", failures=2, reason="boom"))
    assert title.startswith("Watchdog:")
    assert body.startswith("[Watchdog OFFLINE]")
    assert "Consecutive failures: 2" in body

    title_r, body_r = asyncio.run(p._render_alert("recover", failures=0))
    assert "[Watchdog RECOVERED]" in body_r
    assert title_r.startswith("Watchdog:")

    _t, test_body = asyncio.run(p._render_alert("test"))
    assert "[Watchdog RECOVERED]" in test_body
    assert "No action needed" in test_body


def test_english_keeps_custom_template_and_zh_keeps_default(
    tmp_path, monkeypatch
) -> None:
    schema = make_plugin(tmp_path, monkeypatch, {}, locale="en-US")._conf_schema()
    default_zh = schema["alert_template"]["default"]
    custom = "CUSTOM {event} | {target} | {reason}"

    p_en = make_plugin(
        tmp_path / "en", monkeypatch, {"alert_template": custom}, locale="en-US"
    )
    _t, body = asyncio.run(p_en._render_alert("offline", target="bot", reason="x"))
    assert body.startswith("CUSTOM ") and "bot" in body

    p_zh = make_plugin(
        tmp_path / "zh", monkeypatch, {"alert_template": default_zh}, locale="zh-CN"
    )
    _t, zh_body = asyncio.run(p_zh._render_alert("offline", failures=1))
    assert "【QQ 端掉线告警】" in zh_body

    # schema 读取失败时按自定义模板处理，不抛异常
    p_broken = make_plugin(
        tmp_path / "broken",
        monkeypatch,
        {"alert_template": "中文自定义"},
        locale="en-US",
    )
    monkeypatch.setattr(
        p_broken, "_conf_schema", lambda: (_ for _ in ()).throw(RuntimeError("x"))
    )
    assert p_broken._resolve_template("alert_template", "en-US") == "中文自定义"


# ----------------------------------------------------------------------
# 渠道测试结果持久化
# ----------------------------------------------------------------------
class _FakeNotifier:
    name = "email"

    async def send(self, title: str, body: str) -> None:  # noqa: ARG002
        return None


def test_channel_test_result_persists_across_instances(tmp_path, monkeypatch) -> None:
    cfg = {"email_enable": True, "channel_order": ["email"]}
    p = make_plugin(tmp_path, monkeypatch, cfg)
    monkeypatch.setattr(
        p, "_build_notifiers", lambda channel_filter=None: [_FakeNotifier()]
    )

    async def fake_dispatch(*args, **kwargs) -> Any:  # noqa: ARG001
        return SimpleNamespace(ok=True, delivered=["email"], failed=[], skipped=[])

    monkeypatch.setattr(web_mod, "dispatch", fake_dispatch)
    res = asyncio.run(
        p._dashboard_action(
            {"action": "test_channel", "channel": "email"}, username="tester"
        )
    )
    assert res["ok"] is True and res["delivered"] is True
    stored = json.loads((tmp_path / "state.json").read_text(encoding="utf-8"))
    assert stored["channel_tests"]["email"]["ok"] is True
    assert stored["channel_tests"]["email"]["delivered"] == ["email"]

    # 新实例（模拟重启）从 state.json 恢复最近测试结果
    p2 = make_plugin(tmp_path, monkeypatch, cfg)
    assert p2._channel_test_results["email"]["ok"] is True
    payload = p2._dashboard_payload()
    details = {item["key"]: item for item in payload["channel_details"]}
    assert details["email"]["last_test"]["ok"] is True


def test_channel_test_result_persist_failure_is_logged(tmp_path, monkeypatch) -> None:
    p = make_plugin(
        tmp_path, monkeypatch, {"email_enable": True, "channel_order": ["email"]}
    )
    monkeypatch.setattr(
        p, "_build_notifiers", lambda channel_filter=None: [_FakeNotifier()]
    )

    async def fake_dispatch(*args, **kwargs) -> Any:  # noqa: ARG001
        return SimpleNamespace(ok=False, delivered=[], failed=["email"], skipped=[])

    monkeypatch.setattr(web_mod, "dispatch", fake_dispatch)

    def boom(data) -> None:  # noqa: ARG001
        raise OSError("disk full")

    monkeypatch.setattr(p.store, "set_channel_tests", boom)
    res = asyncio.run(
        p._dashboard_action({"action": "test_channel", "channel": "email"})
    )
    assert res["ok"] is True and res["delivered"] is False
    assert p._channel_test_results["email"]["ok"] is False


def test_prune_channel_tests_filters_unknown_stale_and_malformed() -> None:
    now = time.time()
    raw = {
        "email": {
            "ts": now - 5,
            "ok": True,
            "delivered": ["email", 3],
            "failed": "not-a-list",
            "extra": "dropped",
        },
        "stale": {"ts": now - 40 * 86400, "ok": True},
        "unknown": {"ts": now, "ok": True},
        "bad": "not-a-dict",
        "bad_ts": {"ts": "abc"},
        "zero_ts": {"ts": 0},
    }
    cleaned = prune_channel_tests(raw, {"email", "stale"}, now=now)
    assert list(cleaned) == ["email"]
    assert cleaned["email"]["delivered"] == ["email"]
    assert cleaned["email"]["failed"] == []
    assert "extra" not in cleaned["email"]
    assert prune_channel_tests(None) == {}
    assert prune_channel_tests(["x"]) == {}


# ----------------------------------------------------------------------
# 趋势历史持久化
# ----------------------------------------------------------------------
def _point(ts: float, cpu: float = 10.0) -> dict[str, Any]:
    return {
        "available": True,
        "collected_at": ts,
        "cpu": {"percent": cpu},
        "memory": {"percent": 40.0},
        "disk": {"percent": 60.0},
        "process": {"cpu_percent": 1.5, "rss_bytes": 2048},
        "net": {"sent_rate_bps": 100.0, "recv_rate_bps": None},
    }


def test_system_history_throttle_flush_and_reload(tmp_path) -> None:
    sampler = SystemSampler(tmp_path)
    sampler._append_history(_point(1000.0, 11.11))
    history_file = tmp_path / HISTORY_FILENAME
    assert history_file.exists()
    # 首点立即落盘
    assert len(json.loads(history_file.read_text(encoding="utf-8"))) == 1

    # 60s 内第二点只进内存，flush_history 后落盘
    sampler._append_history(_point(1010.0, 22.22))
    assert sampler._history_dirty is True
    assert len(json.loads(history_file.read_text(encoding="utf-8"))) == 1
    sampler.flush_history()
    assert sampler._history_dirty is False
    data = json.loads(history_file.read_text(encoding="utf-8"))
    assert [p["ts"] for p in data] == [1000.0, 1010.0]
    assert data[0]["cpu"] == 11.1
    assert data[0]["net_recv_rate_bps"] is None
    assert data[0]["process_rss_bytes"] == 2048

    # 重新构造采样器（模拟 AstrBot 重启）可恢复趋势
    restored = SystemSampler(tmp_path)
    hist = restored.history()
    assert len(hist) == 2
    assert hist[-1]["cpu"] == 22.2
    assert hist[-1]["net_sent_rate_bps"] == 100.0
    # 未脏时 flush 是空操作
    restored.flush_history()
    assert len(json.loads(history_file.read_text(encoding="utf-8"))) == 2


def test_system_history_load_handles_corrupt_and_caps(tmp_path) -> None:
    history_file = tmp_path / HISTORY_FILENAME
    history_file.write_text("{not-json", encoding="utf-8")
    assert SystemSampler(tmp_path).history() == []

    history_file.write_text(json.dumps([1, "x", {"ts": "bad"}]), encoding="utf-8")
    assert SystemSampler(tmp_path).history() == []

    points: list[Any] = [{"ts": float(i), "cpu": i} for i in range(250)]
    points.extend([{"ts": 999.0, "cpu": "bad"}, "junk"])
    history_file.write_text(json.dumps(points), encoding="utf-8")
    hist = SystemSampler(tmp_path).history()
    assert len(hist) == 240
    assert hist[0]["ts"] == 11.0
    assert hist[-2]["ts"] == 249.0
    assert hist[-1]["ts"] == 999.0
    assert hist[-1]["cpu"] == 0.0
    assert hist[-1]["net_sent_rate_bps"] is None


def test_terminate_flushes_trend_history(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    p._sys_sampler._append_history(_point(2000.0, 33.33))
    p._sys_sampler._append_history(_point(2001.0, 44.44))
    assert p._sys_sampler._history_dirty is True
    asyncio.run(p.terminate())
    data = json.loads((tmp_path / HISTORY_FILENAME).read_text(encoding="utf-8"))
    assert [pt["ts"] for pt in data] == [2000.0, 2001.0]


def test_system_history_write_failure_is_ignored(tmp_path, monkeypatch) -> None:
    sampler = SystemSampler(tmp_path)

    def boom(*args, **kwargs):  # noqa: ARG001
        raise OSError("read only")

    monkeypatch.setattr(Path, "write_text", boom)
    sampler._append_history(_point(3000.0, 50.0))
    assert sampler._history_dirty is True
    # flush 写失败也不抛异常，内存历史仍保留
    sampler.flush_history()
    assert len(sampler.history()) == 1


def test_history_directory_missing_is_silent(tmp_path) -> None:
    """数据目录不存在时 _load_history 不报错（首次运行场景）。"""
    sampler = SystemSampler(tmp_path / "not-created")
    assert sampler.history() == []


@pytest.mark.parametrize("bad_ts", ["nan?", None, []])
def test_history_ts_type_error_is_skipped(tmp_path, bad_ts) -> None:
    history_file = tmp_path / HISTORY_FILENAME
    history_file.write_text(json.dumps([{"ts": bad_ts}]), encoding="utf-8")
    assert SystemSampler(tmp_path).history() == []
