"""Token 用量明细与定时推送测试（v1.4.5）。"""

from __future__ import annotations

import asyncio
import sys
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from datetime import timezone
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from astrbot.api.star import StarTools  # noqa: E402
from astrbot_plugin_qq_watchdog import usage_mixin as usage_mixin_mod  # noqa: E402
from astrbot_plugin_qq_watchdog.main import COMMAND_ALIASES  # noqa: E402
from astrbot_plugin_qq_watchdog.main import QQWatchdogPlugin  # noqa: E402
from astrbot_plugin_qq_watchdog.usage import aggregate_ranges  # noqa: E402
from astrbot_plugin_qq_watchdog.usage import clean_label  # noqa: E402
from astrbot_plugin_qq_watchdog.usage import fmt_rate  # noqa: E402
from astrbot_plugin_qq_watchdog.usage import fmt_tokens  # noqa: E402
from astrbot_plugin_qq_watchdog.usage import local_day_bounds  # noqa: E402
from astrbot_plugin_qq_watchdog.usage import normalize_period  # noqa: E402
from astrbot_plugin_qq_watchdog.usage import normalize_row  # noqa: E402
from astrbot_plugin_qq_watchdog.usage import summarize_usage  # noqa: E402

TZ = timezone(timedelta(hours=8))
NOW = datetime(2026, 12, 22, 10, 0, tzinfo=TZ)


# ---------------------------------------------------------------------------
# 纯逻辑
# ---------------------------------------------------------------------------


def test_normalize_period_aliases() -> None:
    assert normalize_period("") == "7d"
    assert normalize_period("7d") == "7d"
    assert normalize_period("week") == "7d"
    assert normalize_period("近7天") == "7d"
    assert normalize_period("today") == "today"
    assert normalize_period("今日") == "today"
    assert normalize_period(" yesterday ") == "yesterday"
    assert normalize_period("昨天") == "yesterday"
    assert normalize_period("30d") is None
    assert normalize_period(None) == "7d"


def test_local_day_bounds() -> None:
    bounds = local_day_bounds(NOW)
    assert bounds["now"] == NOW
    assert bounds["today_start"] == datetime(2026, 12, 22, 0, 0, tzinfo=TZ)
    assert bounds["yesterday_start"] == datetime(2026, 12, 21, 0, 0, tzinfo=TZ)
    assert bounds["week_start"] == datetime(2026, 12, 15, 0, 0, tzinfo=TZ)


def test_normalize_row_compat_and_idempotent() -> None:
    raw = {
        "created_at": "2026-12-22 01:00:00.123456",  # UTC naive
        "provider_id": " deepseek/deepseek-v4-flash ",
        "provider_model": "deepseek-v4-flash",
        "umo": "group:1",
        "plugin_id": None,
        "status": "COMPLETED",
        "token_input_other": 100,
        "token_input_cached": "50",
        "token_output": 20,
        "duration": 1.5,
    }
    rec = normalize_row(raw)
    assert rec is not None
    assert rec["created_at"] == datetime(2026, 12, 22, 1, 0, 0, 123456, tzinfo=UTC)
    assert rec["provider_id"] == "deepseek/deepseek-v4-flash"
    assert rec["plugin_id"] == ""
    assert rec["status"] == "completed"
    assert rec["input_other"] == 100
    assert rec["input_cached"] == 50
    assert rec["output"] == 20
    again = normalize_row(rec)
    assert again == rec
    assert normalize_row({"created_at": None}) is None
    assert normalize_row({"created_at": "not-a-date"}) is None
    assert normalize_row(object()) is None


def _rec(
    created_at: datetime,
    *,
    provider: str = "deepseek/deepseek-v4-flash",
    umo: str = "group:1",
    plugin: str = "",
    status: str = "completed",
    other: int = 100,
    cached: int = 50,
    output: int = 20,
    duration: float | None = 1.0,
) -> dict[str, Any]:
    return {
        "created_at": created_at,
        "provider_id": provider,
        "provider_model": provider.split("/")[-1],
        "umo": umo,
        "plugin_id": plugin,
        "status": status,
        "token_input_other": other,
        "token_input_cached": cached,
        "token_output": output,
        "duration": duration,
        "is_request": True,
    }


def test_summarize_usage_totals_and_breakdown() -> None:
    rows = [
        _rec(NOW, other=100, cached=300, output=50, duration=2.0),
        _rec(
            NOW,
            provider="xiaomi/mimo-v2.6-flash",
            umo="group:2",
            plugin="astrbot team/astrbot",
            status="error",
            other=10,
            cached=0,
            output=5,
        ),
        _rec(NOW, umo="group:2", other=0, cached=0, output=7, duration=None),
    ]
    s = summarize_usage(rows)
    assert s["calls"] == 3
    assert s["success"] == 2
    assert s["input_other"] == 110
    assert s["input_cached"] == 300
    assert s["input"] == 410
    assert s["output"] == 62
    assert s["total"] == 472
    assert s["cache_hit_rate"] == pytest.approx(300 / 410)
    assert s["avg_duration"] == pytest.approx(1.5)

    assert [m["name"] for m in s["models"]] == [
        "deepseek/deepseek-v4-flash",
        "xiaomi/mimo-v2.6-flash",
    ]
    deepseek = s["models"][0]
    assert deepseek["total"] == 457
    assert deepseek["calls"] == 2 and deepseek["success"] == 2
    assert s["models"][1]["success"] == 0

    assert [x["name"] for x in s["sessions"]] == ["group:1", "group:2"]
    assert s["sessions"][0]["total"] == 450
    assert s["sessions"][1]["calls"] == 2 and s["sessions"][1]["total"] == 22
    assert s["sessions_total"] == 2

    assert s["plugins"][0]["name"] == ""
    assert s["plugins"][0]["total"] == 457
    assert s["plugins"][1]["name"] == "astrbot team/astrbot"
    assert s["plugins"][1]["total"] == 15


def test_summarize_usage_limits_and_empty() -> None:
    rows = [
        _rec(NOW, umo=f"group:{i}", plugin=f"plugin:{i}", other=i * 10)
        for i in range(8)
    ]
    s = summarize_usage(rows, top_sessions=3, top_plugins=2)
    assert len(s["sessions"]) == 3
    assert s["sessions_total"] == 8
    assert len(s["plugins"]) == 2
    assert s["plugins_total"] == 8
    # 按总量倒序：group:7 最高
    assert s["sessions"][0]["name"] == "group:7"

    empty = summarize_usage([])
    assert empty["calls"] == 0 and empty["total"] == 0
    assert empty["cache_hit_rate"] is None
    assert empty["models"] == [] and empty["sessions"] == []


def test_summarize_usage_time_filters() -> None:
    rows = [
        _rec(datetime(2026, 12, 14, 23, 59, tzinfo=TZ), other=1),  # 窗口外
        _rec(datetime(2026, 12, 15, 0, 0, tzinfo=TZ), other=2),  # 7 天起点（含）
        _rec(datetime(2026, 12, 21, 23, 0, tzinfo=TZ), other=4),  # 昨日
        _rec(datetime(2026, 12, 22, 0, 0, tzinfo=TZ), other=8),  # 今日
        _rec(
            datetime(2026, 12, 22, 10, 0, tzinfo=TZ), other=16
        ),  # 恰好 now（今日不含 end）
    ]
    agg = aggregate_ranges(rows, now=NOW)
    assert agg["today"]["calls"] == 1
    assert agg["today"]["total"] == 8 + 50 + 20
    assert agg["yesterday"]["calls"] == 1
    assert agg["yesterday"]["total"] == 4 + 50 + 20
    assert agg["week"]["calls"] == 2
    assert agg["week"]["total"] == (2 + 50 + 20) + (4 + 50 + 20)


def test_fmt_helpers() -> None:
    assert fmt_tokens(1234567) == "1,234,567"
    assert fmt_tokens(None) == "0"
    assert fmt_tokens("bad") == "0"
    assert fmt_rate(0.8333) == "83.3%"
    assert fmt_rate(None) == "—"
    assert fmt_rate("bad") == "—"
    assert clean_label("  a\nb  ") == "a b"
    long = "x" * 80
    out = clean_label(long, 20)
    assert len(out) == 20 and out.endswith("…")


# ---------------------------------------------------------------------------
# 插件：DB 查询、看板、命令、推送
# ---------------------------------------------------------------------------


class FakeMeta:
    def __init__(self, pid: str = "aiocqhttp", name: str = "aiocqhttp") -> None:
        self.id = pid
        self.name = name


class FakeInst:
    def meta(self) -> FakeMeta:
        return FakeMeta()


class FakePM:
    platform_insts = [FakeInst()]


class FakeSession:
    async def __aenter__(self) -> FakeSession:
        return self

    async def __aexit__(self, *args: Any) -> bool:
        return False


class FakeDatabase:
    def __init__(self) -> None:
        self.queries = 0

    def get_db(self) -> FakeSession:
        self.queries += 1
        return FakeSession()


class FakeContext:
    def __init__(self, db: Any = None) -> None:
        self.platform_manager = FakePM()
        self.registered_web_apis: list = []
        self._db = db

    async def get_locale(self, umo: Any = None) -> str:  # noqa: ARG002
        return "zh-CN"

    def get_platform_inst(self, platform_id: Any) -> None:  # noqa: ARG002
        return None

    def register_web_api(self, *args: Any, **kwargs: Any) -> None:
        self.registered_web_apis.append(args[0] if args else "")

    def get_all_providers(self) -> list:
        return []

    def get_db(self) -> Any:
        if self._db is None:
            raise AttributeError("no db")
        return self._db


class FakeConfig(dict):
    def save_config(self) -> None:
        self["_saved"] = True


class FakeEvent:
    unified_msg_origin = "webchat:FriendMessage:tester"

    def __init__(self, admin: bool = True) -> None:
        self._admin = admin

    def plain_result(self, text: str) -> str:
        return text

    def is_admin(self) -> bool:
        return self._admin


def make_plugin(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    ctx: FakeContext,
    cfg: dict[str, Any] | None = None,
) -> QQWatchdogPlugin:
    monkeypatch.setattr(
        StarTools, "get_data_dir", classmethod(lambda cls, n=None: tmp_path)
    )
    return QQWatchdogPlugin(ctx, config=FakeConfig(cfg or {}))


def _fixed_bounds() -> dict[str, datetime]:
    return local_day_bounds(NOW)


def _patch_fetch(
    monkeypatch: pytest.MonkeyPatch, rows: list[dict[str, Any]]
) -> dict[str, Any]:
    calls: dict[str, Any] = {"count": 0, "starts": []}

    async def _fake_fetch(db: Any, start_utc: datetime) -> list[dict[str, Any]]:
        calls["count"] += 1
        calls["starts"].append(start_utc)
        return list(rows)

    monkeypatch.setattr(usage_mixin_mod, "fetch_usage_rows", _fake_fetch)
    monkeypatch.setattr(usage_mixin_mod, "local_day_bounds", _fixed_bounds)
    return calls


def _sample_rows() -> list[dict[str, Any]]:
    return [
        _rec(
            datetime(2026, 12, 22, 9, 0, tzinfo=TZ),
            umo="group:1",
            other=100,
            cached=300,
            output=50,
        ),
        _rec(
            datetime(2026, 12, 21, 20, 0, tzinfo=TZ),
            umo="group:2",
            plugin="astrbot team/astrbot",
            other=200,
            cached=100,
            output=80,
        ),
        # UTC 时间字符串同样可被规范化（历史 provider_stats 的存储形式）
        {
            "created_at": "2026-12-15 00:00:00",
            "provider_id": "xiaomi/mimo-v2.6-flash",
            "provider_model": "mimo-v2.6-flash",
            "umo": "group:1",
            "plugin_id": None,
            "status": "completed",
            "token_input_other": 10,
            "token_input_cached": 20,
            "token_output": 5,
        },
    ]


def test_refresh_usage_payload_and_cache(tmp_path, monkeypatch) -> None:
    rows = _sample_rows()
    calls = _patch_fetch(monkeypatch, rows)
    ctx = FakeContext(db=FakeDatabase())
    p = make_plugin(tmp_path, monkeypatch, ctx)

    payload = asyncio.run(p._refresh_usage(force=True))
    assert payload["enabled"] is True
    assert payload["updated_at"] > 0
    assert payload["stale"] is False
    assert payload["error"] == ""
    assert payload["today"]["calls"] == 1
    assert payload["today"]["total"] == 450
    assert payload["yesterday"]["calls"] == 1
    assert payload["yesterday"]["total"] == 380
    assert payload["week"]["calls"] == 2
    assert payload["week"]["total"] == 415
    assert calls["count"] == 1
    # 查询起点 = 固定 now 的 7 天前 00:00（UTC）
    assert calls["starts"][0] == datetime(2026, 12, 14, 16, 0, tzinfo=UTC)

    # 未到期且未强制 → 复用缓存，不再查库
    again = asyncio.run(p._refresh_usage())
    assert again["updated_at"] == payload["updated_at"]
    assert calls["count"] == 1

    # 强制刷新 → 再查一次
    asyncio.run(p._refresh_usage(force=True))
    assert calls["count"] == 2


def test_refresh_usage_error_paths(tmp_path, monkeypatch) -> None:
    _patch_fetch(monkeypatch, [])
    ctx = FakeContext(db=None)
    p = make_plugin(tmp_path, monkeypatch, ctx, {"usage_enable": True})
    payload = asyncio.run(p._refresh_usage(force=True))
    assert payload["error"]
    assert payload["today"]["calls"] == 0

    async def _boom_fetch(db: Any, start_utc: datetime) -> list[dict[str, Any]]:
        raise RuntimeError("db down")

    monkeypatch.setattr(usage_mixin_mod, "fetch_usage_rows", _boom_fetch)
    ctx2 = FakeContext(db=FakeDatabase())
    p2 = make_plugin(tmp_path, monkeypatch, ctx2, {"usage_enable": True})
    payload2 = asyncio.run(p2._refresh_usage(force=True))
    assert "db down" in payload2["error"]

    ctx3 = FakeContext(db=FakeDatabase())
    p3 = make_plugin(tmp_path, monkeypatch, ctx3, {"usage_enable": False})
    payload3 = asyncio.run(p3._refresh_usage(force=True))
    assert payload3["enabled"] is False
    assert payload3["today"] == {}


def test_format_usage_text_ranges_and_disabled(tmp_path, monkeypatch) -> None:
    rows = _sample_rows()
    _patch_fetch(monkeypatch, rows)
    ctx = FakeContext(db=FakeDatabase())
    p = make_plugin(tmp_path, monkeypatch, ctx)
    payload = asyncio.run(p._refresh_usage(force=True))

    default = p._format_usage_text(payload, "zh-CN")
    assert "Token 用量（近 7 天）" in default
    assert "合计：415 tokens" in default
    assert "调用 2 次（成功 2）" in default
    assert "输入 330（缓存命中 36.4%）· 输出 85" in default
    assert "按模型：" in default
    assert "deepseek/deepseek-v4-flash：380 tokens · 1 次" in default
    assert "xiaomi/mimo-v2.6-flash：35 tokens · 1 次" in default
    # 精简版：消息文本不再展开会话 / 插件明细（仅看板展示）
    assert "按会话" not in default
    assert "按插件" not in default
    assert "group:2" not in default
    assert "astrbot team/astrbot" not in default
    assert "未缓存" not in default
    assert "更新时间：" in default

    today = p._format_usage_text(payload, "zh-CN", "today")
    assert "Token 用量（今日）" in today
    assert "合计：450 tokens" in today
    yesterday = p._format_usage_text(payload, "zh-CN", "昨日")
    assert "Token 用量（昨日）" in yesterday
    assert "合计：380 tokens" in yesterday

    bad = p._format_usage_text(payload, "zh-CN", "30d")
    assert "未知范围：30d" in bad

    assert "未启用" in p._format_usage_text({"enabled": False}, "zh-CN")

    payload["today"] = {}
    empty = p._format_usage_text(payload, "zh-CN", "today")
    assert "暂无 Token 用量记录" in empty

    payload["error"] = "boom"
    err_text = p._format_usage_text(payload, "zh-CN", "today")
    assert "读取 Token 用量失败：boom" in err_text


def test_format_usage_text_english_and_unknown_names(tmp_path, monkeypatch) -> None:
    rows = [
        {
            "created_at": datetime(2026, 12, 22, 9, 30, tzinfo=TZ),
            "provider_id": "",
            "provider_model": "",
            "umo": "",
            "plugin_id": "",
            "status": "completed",
            "token_input_other": 10,
            "token_input_cached": 0,
            "token_output": 5,
        }
    ]
    _patch_fetch(monkeypatch, rows)
    ctx = FakeContext(db=FakeDatabase())
    p = make_plugin(tmp_path, monkeypatch, ctx)
    payload = asyncio.run(p._refresh_usage(force=True))
    text = p._format_usage_text(payload, "en-US", "today")
    assert "Token usage (today)" in text
    assert "Total: 15 tokens" in text
    assert "Input 10 (cache hit 0.0%) · Output 5" in text
    assert "unknown model" in text
    assert "unknown session" not in text
    assert "main flow" not in text
    assert "Updated:" in text


def test_format_usage_text_models_top3_only(tmp_path, monkeypatch) -> None:
    rows = [
        _rec(
            NOW - timedelta(minutes=5),
            provider=f"m/{name}",
            other=500 - i * 100,
            cached=0,
            output=0,
        )
        for i, name in enumerate(["a", "b", "c", "d", "e"])
    ]
    _patch_fetch(monkeypatch, rows)
    p = make_plugin(tmp_path, monkeypatch, FakeContext(db=FakeDatabase()))
    payload = asyncio.run(p._refresh_usage(force=True))
    text = p._format_usage_text(payload, "zh-CN", "today")
    assert "按模型：" in text
    for name in ("m/a", "m/b", "m/c"):
        assert f"- {name}：" in text
    assert "m/d" not in text
    assert "m/e" not in text


def test_cmd_usage_and_alias(tmp_path, monkeypatch) -> None:
    _patch_fetch(monkeypatch, _sample_rows())
    ctx = FakeContext(db=FakeDatabase())
    p = make_plugin(tmp_path, monkeypatch, ctx)

    async def _collect(event: FakeEvent, period: str = "") -> str:
        chunks = []
        async for item in p.cmd_usage(event, period):
            chunks.append(str(item))
        return "\n".join(chunks)

    text = asyncio.run(_collect(FakeEvent(), "7d"))
    assert "Token 用量（近 7 天）" in text
    text_today = asyncio.run(_collect(FakeEvent(), "today"))
    assert "Token 用量（今日）" in text_today
    denied = asyncio.run(_collect(FakeEvent(admin=False)))
    assert "仅管理员" in denied or "管理员" in denied
    assert COMMAND_ALIASES["wd_usage"] == {"词元用量"}


def test_dashboard_includes_usage_and_action(tmp_path, monkeypatch) -> None:
    rows = _sample_rows()
    _patch_fetch(monkeypatch, rows)
    ctx = FakeContext(db=FakeDatabase())
    p = make_plugin(tmp_path, monkeypatch, ctx)

    payload = asyncio.run(p._refresh_usage(force=True))
    dash = p._dashboard_payload()
    assert isinstance(dash.get("usage"), dict)
    assert dash["usage"]["today"]["calls"] == 1
    assert dash["usage"]["updated_at"] == payload["updated_at"]

    res = asyncio.run(p._dashboard_action({"action": "refresh_usage"}))
    assert res["ok"] is True
    assert res["usage"]["week"]["total"] == 415

    # 保存配置时清空用量缓存时间（但不报错）
    p._apply_runtime_config()
    assert p._usage_cache["at"] == 0.0


def test_maybe_usage_push_daily_dedup(tmp_path, monkeypatch) -> None:
    _patch_fetch(monkeypatch, _sample_rows())
    ctx = FakeContext(db=FakeDatabase())
    p = make_plugin(
        tmp_path,
        monkeypatch,
        ctx,
        {
            "usage_daily_enable": True,
            "usage_daily_time": "09:00",
            "usage_weekly_enable": False,
        },
    )
    sent: list[tuple[str, str, str, str]] = []

    async def _fake_send(event, title, body, label, **kwargs):  # noqa: ARG001
        sent.append((event, title, body, label))

    monkeypatch.setattr(p, "_send_rendered", _fake_send)

    # 08:59 未到点
    assert asyncio.run(p._maybe_usage_push(datetime(2026, 12, 22, 8, 59))) is False
    assert sent == []

    assert asyncio.run(p._maybe_usage_push(datetime(2026, 12, 22, 9, 0))) is True
    assert len(sent) == 1
    event, title, body, label = sent[0]
    assert event == "usage_daily" and label == "usage_daily"
    assert "Token 用量日报（2026-12-22）" in title
    assert "昨日（12-21）：380 tokens" in body
    assert "近 7 天（12-15 ~ 12-21）：415 tokens" in body
    assert "近 7 天日均：" in body
    assert "按模型：" in body
    assert "deepseek/deepseek-v4-flash：380 tokens · 1 次" in body
    assert "按会话" not in body
    assert "按插件" not in body

    # 同日不再重复
    assert asyncio.run(p._maybe_usage_push(datetime(2026, 12, 22, 10, 0))) is False
    assert len(sent) == 1

    # 次日再次发送
    assert asyncio.run(p._maybe_usage_push(datetime(2026, 12, 23, 9, 5))) is True
    assert len(sent) == 2
    assert "2026-12-23" in sent[1][1]


def test_maybe_usage_push_weekly_and_disabled(tmp_path, monkeypatch) -> None:
    _patch_fetch(monkeypatch, _sample_rows())
    ctx = FakeContext(db=FakeDatabase())
    p = make_plugin(
        tmp_path,
        monkeypatch,
        ctx,
        {
            "usage_daily_enable": False,
            "usage_weekly_enable": True,
            "usage_weekly_weekday": "mon",
            "usage_weekly_time": "09:00",
        },
    )
    sent: list[tuple[str, str, str]] = []

    async def _fake_send(event, title, body, label, **kwargs):  # noqa: ARG001
        sent.append((event, title, body))

    monkeypatch.setattr(p, "_send_rendered", _fake_send)

    # 2026-12-22 是周二 → 不发
    assert asyncio.run(p._maybe_usage_push(datetime(2026, 12, 22, 9, 30))) is False
    # 2026-12-21 是周一，08:00 未到点
    assert asyncio.run(p._maybe_usage_push(datetime(2026, 12, 21, 8, 0))) is False
    # 周一 09:00 → 发周报
    assert asyncio.run(p._maybe_usage_push(datetime(2026, 12, 21, 9, 0))) is True
    assert len(sent) == 1
    assert sent[0][0] == "usage_weekly"
    assert "Token 用量周报（2026-12-21）" in sent[0][1]
    # 同一天不重复
    assert asyncio.run(p._maybe_usage_push(datetime(2026, 12, 21, 10, 0))) is False

    # usage_enable=False 时即使到点也不推送
    p2 = make_plugin(
        tmp_path,
        monkeypatch,
        FakeContext(db=FakeDatabase()),
        {
            "usage_enable": False,
            "usage_daily_enable": True,
            "usage_daily_time": "00:00",
        },
    )
    monkeypatch.setattr(p2, "_send_rendered", _fake_send)
    assert asyncio.run(p2._maybe_usage_push(datetime(2026, 12, 22, 12, 0))) is False


def test_render_usage_push_empty_and_error(tmp_path, monkeypatch) -> None:
    _patch_fetch(monkeypatch, [])
    ctx = FakeContext(db=FakeDatabase())
    p = make_plugin(tmp_path, monkeypatch, ctx)
    _title, body = asyncio.run(p._render_usage_push("daily", NOW))
    assert "暂无 Token 用量记录" in body

    p2 = make_plugin(tmp_path, monkeypatch, FakeContext(db=None))
    # FakeContext(db=None).get_db() 抛 AttributeError → 走 error 分支
    _title2, body2 = asyncio.run(p2._render_usage_push("weekly", NOW))
    assert "读取 Token 用量失败" in body2


def test_config_check_reports_bad_usage_time(tmp_path, monkeypatch) -> None:
    ctx = FakeContext(db=FakeDatabase())
    p = make_plugin(
        tmp_path,
        monkeypatch,
        ctx,
        {"usage_daily_time": "9点", "usage_weekly_time": "25:99"},
    )
    issues = p._config_check_issues("zh-CN")
    assert any("usage_daily_time" in item for item in issues)
    assert any("usage_weekly_time" in item for item in issues)


def test_schema_has_usage_keys() -> None:
    import json

    root = Path(__file__).resolve().parents[1]
    schema = json.loads((root / "_conf_schema.json").read_text(encoding="utf-8"))
    expected = {
        "usage_enable": True,
        "usage_daily_enable": False,
        "usage_daily_time": "09:00",
        "usage_weekly_enable": False,
        "usage_weekly_weekday": "mon",
        "usage_weekly_time": "09:00",
    }
    for key, default in expected.items():
        assert key in schema, key
        assert schema[key]["default"] == default, key
    for loc in ("zh-CN", "en-US"):
        data = json.loads(
            (root / ".astrbot-plugin" / "i18n" / f"{loc}.json").read_text(
                encoding="utf-8"
            )
        )
        assert set(data["config"]) == set(schema)
