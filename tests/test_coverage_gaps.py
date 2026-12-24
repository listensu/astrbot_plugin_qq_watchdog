"""覆盖率补盲测试：看板接口/动作、监控循环、非 OneBot 探活失败分支。"""

from __future__ import annotations

import asyncio
import json
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from astrbot.api import web as web_api
from astrbot.api.star import StarTools
from astrbot_plugin_qq_watchdog import platform_health as ph
from astrbot_plugin_qq_watchdog import probe as probe_mod
from astrbot_plugin_qq_watchdog import web_mixin as web_mod
from astrbot_plugin_qq_watchdog import watch_mixin as watch_mod
from astrbot_plugin_qq_watchdog.group_watch import GroupEventWatcher
from astrbot_plugin_qq_watchdog.main import QQWatchdogPlugin
from astrbot_plugin_qq_watchdog.probe import ProbeResult
from astrbot_plugin_qq_watchdog.state_machine import WatchState


class FakeContext:
    def __init__(self, locale: str = "zh-CN", register: bool = True) -> None:
        self.locale = locale
        self.platform_manager = type("PM", (), {"platform_insts": []})()
        self.registered_web_apis: list = []
        if not register:
            self.register_web_api = None  # type: ignore[assignment]

    async def get_locale(self, umo=None) -> str:  # noqa: ARG002
        return self.locale

    def get_platform_inst(self, platform_id):  # noqa: ARG002
        return None

    def register_web_api(self, route, handler, methods, desc) -> None:
        self.registered_web_apis.append((route, handler, methods, desc))


class RaisingContext(FakeContext):
    def register_web_api(self, route, handler, methods, desc) -> None:  # noqa: ARG002
        raise RuntimeError("register failed")


class FakeConfig(dict):
    def save_config(self) -> None:
        self["_saved"] = True


class FakeRequest:
    def __init__(self, method: str = "GET", query: dict | None = None, body=None):
        self.method = method
        self.username = "tester"
        self.query = query or {}
        self._body = body if body is not None else {}

    async def json(self, default=None):  # noqa: ARG002
        return self._body


class FakeProbe:
    def __init__(self, ok: bool = True, reason: str = "") -> None:
        self.platform_id = "aiocqhttp"
        self.ok = ok
        self.reason = reason

    async def probe(self) -> ProbeResult:
        return ProbeResult(ok=self.ok, method="instance", reason=self.reason)


class FakeNotifier:
    name = "email"

    async def send(self, title: str, text: str) -> bool:
        return True


def make_plugin(
    tmp_path,
    monkeypatch,
    cfg: dict | None = None,
    ctx: FakeContext | None = None,
) -> QQWatchdogPlugin:
    monkeypatch.setattr(
        StarTools, "get_data_dir", classmethod(lambda cls, n=None: tmp_path)
    )
    return QQWatchdogPlugin(ctx or FakeContext(), config=FakeConfig(cfg or {}))


def _boom(*args: Any, **kwargs: Any) -> Any:
    raise RuntimeError("boom")


def _set_store(p: QQWatchdogPlugin, **updates: Any) -> None:
    data = p.store.load()
    data.update(updates)
    p.store.save(data)


# ----------------------------------------------------------------------
# web_mixin：路由 / 配置面板异常分支
# ----------------------------------------------------------------------
def test_request_query_locale_handles_broken_query() -> None:
    class BadQuery:
        def get(self, key: str) -> Any:  # noqa: ARG002
            raise RuntimeError("bad query")

    assert web_mod._request_query_locale(SimpleNamespace(query=BadQuery())) == "zh-CN"


def test_web_routes_reject_non_dict_payloads(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    monkeypatch.setattr(
        web_api, "request", FakeRequest("POST", body=["not", "a", "dict"])
    )
    dash = json.loads(asyncio.run(p._web_dashboard()).body.decode("utf-8"))
    assert dash["ok"] is False and dash["error"] == "unknown action"
    settings = json.loads(asyncio.run(p._web_settings()).body.decode("utf-8"))
    assert settings == {"ok": False, "error": "设置数据格式错误"}


def test_conf_schema_and_i18n_read_errors(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)

    def bad_read(self, encoding=None):  # noqa: ARG001
        raise OSError("unreadable")

    with monkeypatch.context() as m:
        m.setattr(Path, "read_text", bad_read)
        assert p._conf_schema() == {}
        assert p._settings_i18n("en-US") == {}

    with monkeypatch.context() as m:
        m.setattr(Path, "read_text", lambda self, encoding=None: "{}")
        assert p._settings_payload()["schema"] == {}


def test_settings_payload_skips_invalid_schema_and_uses_meta_labels(
    tmp_path, monkeypatch
) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    monkeypatch.setattr(
        p,
        "_conf_schema",
        lambda: {
            "bad": "not-a-dict",
            "no_type": {"description": "missing type"},
            "choice": {"type": "string", "labels": ["A", "B"], "default": "A"},
        },
    )
    monkeypatch.setattr(p, "_settings_i18n", lambda locale="zh-CN": {})
    payload = p._settings_payload()
    assert set(payload["schema"]) == {"choice"}
    assert payload["schema"]["choice"]["labels"] == ["A", "B"]


def test_save_settings_non_dict_bool_and_list_none(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    bad = asyncio.run(p._save_settings(["not", "dict"]))  # type: ignore[arg-type]
    assert bad["ok"] is False and "格式错误" in bad["error"]

    res_bool = asyncio.run(p._save_settings({"email_enable": "yes"}))
    assert res_bool["ok"] is True and p.config["email_enable"] is True
    res_list = asyncio.run(p._save_settings({"watch_targets": None}))
    assert res_list["ok"] is True and p.config["watch_targets"] == []


def test_save_settings_handles_save_and_fingerprint_errors(
    tmp_path, monkeypatch
) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    monkeypatch.setattr(p.config, "save_config", _boom)
    failed = asyncio.run(p._save_settings({"probe_interval": 15}))
    assert failed["ok"] is False and "保存配置失败" in failed["error"]

    p2 = make_plugin(tmp_path / "ok", monkeypatch)

    async def bad_fp() -> None:
        raise RuntimeError("kv down")

    monkeypatch.setattr(p2, "_load_secret_fingerprint", bad_fp)
    saved = asyncio.run(p2._save_settings({"probe_interval": 15}))
    assert saved["ok"] is True and p2.config["probe_interval"] == 15


def test_apply_runtime_config_error_and_duplicate_service_target(
    tmp_path, monkeypatch
) -> None:
    p = make_plugin(
        tmp_path, monkeypatch, {"watch_targets": ["dup"], "escalate_after": 0}
    )
    monkeypatch.setattr(p, "_persist_target_state", _boom)
    monkeypatch.setattr(p, "_on_balance_config_changed", _boom)
    monkeypatch.setattr(p, "_on_usage_config_changed", _boom)
    p.config["service_targets"] = ["dup=http://127.0.0.1:9/health"]
    p._apply_runtime_config()
    assert p._targets == ["dup"]
    assert any("重复" in err for err in p._service_config_errors)


def test_register_web_api_handles_missing_and_raising_context(
    tmp_path, monkeypatch
) -> None:
    missing = FakeContext(register=False)
    p = make_plugin(tmp_path / "missing", monkeypatch, ctx=missing)
    p._register_web_api()  # 不抛异常即覆盖提前返回

    raising = RaisingContext()
    p2 = make_plugin(tmp_path / "raising", monkeypatch, ctx=raising)
    p2._register_web_api()


def test_web_metrics_endpoint_and_system_metrics(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    monkeypatch.setattr(
        p,
        "_system_snapshot",
        lambda: {
            "available": True,
            "net": {"sent_rate_bps": 10.5, "recv_rate_bps": 20.5},
        },
    )
    monkeypatch.setattr(
        p._breaker,
        "snapshot",
        lambda: {"email": {"failures": 2, "open_until": time.time() + 60}},
    )
    resp = asyncio.run(p._web_metrics())
    assert resp.media_type.startswith("text/plain")
    text = resp.body.decode("utf-8")
    assert "astrbot_watchdog_breaker_open" in text
    assert "astrbot_watchdog_net_sent_rate_bytes_per_second" in text


def test_system_snapshot_collect_error_and_trend_maintenance_error(
    tmp_path, monkeypatch
) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    p._sys_sampler = SimpleNamespace(collect=_boom, history=lambda: [])
    snap = p._system_snapshot()
    assert snap["available"] is False and snap["reason"] == "boom"

    monkeypatch.setattr(p, "_maintenance_now", _boom)
    trend = p._trend_payload()
    assert trend["maintenance"] == {"active": False, "until": 0.0}


def test_channel_details_handles_bad_config_and_breaker(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    monkeypatch.setattr(p, "_channels_cfg", _boom)
    monkeypatch.setattr(p, "_build_notifiers", lambda channel_filter=None: [])
    monkeypatch.setattr(p, "_channels_config_warnings", lambda locale="zh-CN": [])
    details, warnings = p._channel_details()
    assert warnings == [] and details

    p.config["email_enable"] = True
    monkeypatch.setattr(p, "_channels_cfg", lambda: ["not", "dict"])
    details2, _ = p._channel_details()
    assert details2

    monkeypatch.setattr(p, "_channels_cfg", lambda: {"email": {"enable": True}})
    monkeypatch.setattr(p, "_build_notifiers", _boom)
    monkeypatch.setattr(p, "_channels_config_warnings", _boom)
    monkeypatch.setattr(p._breaker, "snapshot", _boom)
    details3, warnings3 = p._channel_details(locale="en-US")
    email = {item["key"]: item for item in details3}["email"]
    assert email["enabled"] is True and email["configured"] is False
    assert any("configuration incomplete" in issue for issue in email["issues"])
    assert warnings3 == []


def test_dashboard_payload_handles_hook_and_notifier_errors(
    tmp_path, monkeypatch
) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    monkeypatch.setattr(p, "_schedule_balance_refresh", _boom, raising=False)
    monkeypatch.setattr(p, "_schedule_usage_refresh", _boom, raising=False)
    monkeypatch.setattr(p, "_build_notifiers", _boom)
    payload = p._dashboard_payload()
    assert payload["channels"] == []


def test_dashboard_action_probe_ack_mute_edges(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch, {"watch_targets": ["aiocqhttp"]})

    probe_unknown = asyncio.run(
        p._dashboard_action({"action": "probe", "target": "missing"})
    )
    assert probe_unknown["ok"] is False and "unknown target" in probe_unknown["error"]

    async def none_probe(target: str) -> Any:  # noqa: ARG001
        return None

    monkeypatch.setattr(p, "_probe_once", none_probe)
    probe_none = asyncio.run(p._dashboard_action({"action": "probe", "target": "all"}))
    assert probe_none["ok"] is False and "unknown target" in probe_none["error"]

    async def ok_probe(target: str) -> Any:  # noqa: ARG001
        return p.sm, p.probe, True, "instance", "", 0.01

    monkeypatch.setattr(p, "_probe_once", ok_probe)
    probe_ok = asyncio.run(
        p._dashboard_action({"action": "probe", "target": p._primary_target})
    )
    assert probe_ok["ok"] is True and probe_ok["online"] is True

    ack_unknown = asyncio.run(
        p._dashboard_action({"action": "ack", "target": "missing"})
    )
    assert ack_unknown["ok"] is False

    mute_bad = asyncio.run(
        p._dashboard_action({"action": "mute", "target": "missing", "minutes": "bad"})
    )
    assert mute_bad["ok"] is False

    mute_off = asyncio.run(
        p._dashboard_action(
            {"action": "mute", "target": p._primary_target, "minutes": 0}
        )
    )
    assert mute_off == {"ok": True, "action": "mute", "minutes": 0}
    mute_on = asyncio.run(
        p._dashboard_action(
            {"action": "mute", "target": p._primary_target, "minutes": "bad"}
        )
    )
    assert mute_on == {"ok": True, "action": "mute", "minutes": 60}


def test_export_import_skip_invalid_schema_and_none_values(
    tmp_path, monkeypatch
) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    monkeypatch.setattr(
        p,
        "_conf_schema",
        lambda: {
            "bad": "not-a-dict",
            "no_type": {},
            "good": {"type": "string", "default": "v"},
            "secret": {"type": "string", "secret": True},
        },
    )
    exported = p._export_settings_payload()
    assert exported["settings"] == {"good": "v"}
    assert exported["excluded_secret_keys"] == ["secret"]

    extracted = p._extract_import_settings(
        {"settings": {"bad": 1, "no_type": 2, "good": "new"}}
    )
    assert extracted == {"good": "new"}

    p2 = make_plugin(tmp_path / "p2", monkeypatch)
    assert p2._extract_import_settings({"settings": {"watch_targets": None}}) == {}


# ----------------------------------------------------------------------
# watch_mixin：主循环 / 群事件 / 定时推送 / 补发分支
# ----------------------------------------------------------------------
def test_watch_loop_runs_cycle_and_flushes(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch, {"probe_interval": 5, "enabled": True})
    p._stop_event = asyncio.Event()
    calls: list[str] = []

    async def fake_sleep(_seconds: float) -> None:
        return None

    async def fake_cycle() -> None:
        calls.append("cycle")
        p._stop_event.set()

    monkeypatch.setattr(watch_mod.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(p, "_schedule_balance_refresh", lambda: calls.append("balance"))
    monkeypatch.setattr(p, "_run_probe_cycle", fake_cycle)
    monkeypatch.setattr(p.store, "flush", lambda: calls.append("flush"))
    asyncio.run(p._watch_loop())
    assert calls == ["balance", "cycle", "flush"]


def test_watch_loop_disabled_and_timeout_branch(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch, {"probe_interval": 5, "enabled": False})
    p._stop_event = asyncio.Event()
    calls: list[str] = []

    async def fake_sleep(_seconds: float) -> None:
        return None

    async def fake_wait_for(awaitable: Any, timeout: float) -> Any:  # noqa: ARG001
        awaitable.close()
        p._stop_event.set()
        raise asyncio.TimeoutError

    monkeypatch.setattr(watch_mod.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(watch_mod.asyncio, "wait_for", fake_wait_for)
    monkeypatch.setattr(p, "_spawn_scheduled_reports", lambda: calls.append("spawn"))
    asyncio.run(p._watch_loop())
    assert calls == ["spawn"]


def test_watch_loop_logs_cycle_exception(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch, {"probe_interval": 5, "enabled": True})
    p._stop_event = asyncio.Event()

    async def fake_sleep(_seconds: float) -> None:
        return None

    async def bad_cycle() -> None:
        p._stop_event.set()
        raise RuntimeError("cycle boom")

    monkeypatch.setattr(watch_mod.asyncio, "sleep", fake_sleep)
    monkeypatch.setattr(p, "_record_system_history", lambda: None)
    monkeypatch.setattr(p, "_run_probe_cycle", bad_cycle)
    asyncio.run(p._watch_loop())  # 异常被记录，不向外抛


def test_run_probe_cycle_handles_extra_target_and_group_errors(
    tmp_path, monkeypatch
) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    p._extra_sms = {
        "none-probe": p._new_state_machine(),
        "bad-target": p._new_state_machine(),
    }
    p._extra_probes = {"bad-target": SimpleNamespace()}
    calls: list[Any] = []

    async def fake_target_cycle(target: str, sm: Any, probe: Any) -> list[Any]:  # noqa: ARG001
        calls.append(target)
        if target == "bad-target":
            raise RuntimeError("target exploded")
        return []

    async def fake_dispatch(actions: list[Any]) -> None:
        calls.append(("dispatch", actions))

    async def fake_flush(*, force: bool = False) -> dict[str, int]:
        calls.append(("flush", force))
        return {}

    async def bad_group_events() -> None:
        raise RuntimeError("group exploded")

    monkeypatch.setattr(p, "_run_target_cycle", fake_target_cycle)
    monkeypatch.setattr(p, "_dispatch_cycle_actions", fake_dispatch)
    monkeypatch.setattr(p, "_flush_undelivered", fake_flush)
    monkeypatch.setattr(p, "_check_group_events", bad_group_events)
    monkeypatch.setattr(p, "_spawn_scheduled_reports", lambda: calls.append("spawn"))

    asyncio.run(p._run_probe_cycle())
    assert "none-probe" not in calls
    assert "bad-target" in calls
    assert ("flush", False) in calls
    assert "spawn" in calls


def test_run_target_cycle_clears_flapping_when_disabled(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch, {"flap_window": 0})
    p.probe = FakeProbe(ok=True)
    snap = p.sm.snapshot
    snap.flapping = True
    snap.flap_count = 2
    snap.flap_window_start = time.time()
    snap.flap_recover_ts = time.time()
    actions = asyncio.run(p._run_target_cycle(p._primary_target, p.sm, p.probe))
    assert actions == []
    assert snap.flapping is False and snap.flap_count == 0


def test_stats_bucket_legacy_top_level_days(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    days = {"2026-12-24": {"offline_seconds": 5.0}}
    _set_store(p, stats={"days": days})
    bucket = p._stats_bucket("any-target")
    assert bucket["days"] == days


def test_repeat_alert_due_handles_invalid_interval(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch, {"repeat_alert_interval": "bad"})
    p.sm.snapshot.state = WatchState.OFFLINE.value
    p.sm.snapshot.acked = False
    p.sm.snapshot.last_alert_ts = time.time() - 9999
    assert p._repeat_alert_due(time.time()) is False


def test_escalate_channels_and_stage_parsing_edges(tmp_path, monkeypatch) -> None:
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {"escalate_channels": "email，webhook", "escalate_stages": "60:email，bad"},
    )
    assert p._escalate_channels() == ["email", "webhook"]
    stages, errors = p._parse_escalate_stages()
    assert stages == [(60, ["email"])]
    assert errors and "应为 延迟秒数" in errors[0]

    p.config["escalate_channels"] = 123
    assert p._escalate_channels() == []

    p.config["escalate_stages"] = ["60:email", "", "bad", "abc:email", "0:email"]
    stages2, errors2 = p._parse_escalate_stages()
    assert stages2 == [(60, ["email"])]
    assert any("延迟秒数无效" in err for err in errors2)
    assert any("需大于 0" in err for err in errors2)
    assert p._escalate_channels_for(99) == []


def test_next_escalation_without_start_time(tmp_path, monkeypatch) -> None:
    p = make_plugin(
        tmp_path, monkeypatch, {"escalate_stages": ["60:email"], "escalate_after": 0}
    )
    p.sm.snapshot.state = WatchState.OFFLINE.value
    p.sm.snapshot.acked = False
    p.sm.snapshot.offline_since = 0.0
    p.sm.snapshot.last_alert_ts = 0.0
    assert p._next_escalation(time.time()) is None


def test_record_system_history_without_sampler(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    p._sys_sampler = None
    p._record_system_history()  # 应直接返回


def test_resolve_offline_cause_handles_exception(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)

    async def boom(*args: Any, **kwargs: Any) -> Any:  # noqa: ARG001
        raise RuntimeError("network probe failed")

    monkeypatch.setattr(probe_mod, "check_external_connectivity", boom)
    assert asyncio.run(p._resolve_offline_cause(p.sm)) == "unknown"
    assert p.sm.snapshot.offline_cause == "unknown"


def test_spawn_scheduled_reports_without_loop_and_task_failure(
    tmp_path, monkeypatch
) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    p._reports_task = None
    p._spawn_scheduled_reports()
    assert p._reports_task is None

    def fail_create(coro: Any) -> Any:
        coro.close()
        raise RuntimeError("cannot create task")

    monkeypatch.setattr(
        watch_mod.asyncio,
        "get_running_loop",
        lambda: SimpleNamespace(create_task=fail_create),
    )
    p._spawn_scheduled_reports()
    assert p._reports_task is None


def test_run_scheduled_reports_cancel_and_flush_error(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)

    async def cancelled(now=None) -> None:  # noqa: ARG001
        raise asyncio.CancelledError

    monkeypatch.setattr(p, "_maybe_scheduled_reports", cancelled)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(p._run_scheduled_reports())

    called: list[str] = []

    async def ok(now=None) -> None:  # noqa: ARG001
        called.append("ok")

    monkeypatch.setattr(p, "_maybe_scheduled_reports", ok)
    monkeypatch.setattr(p.store, "flush", _boom)
    asyncio.run(p._run_scheduled_reports())
    assert called == ["ok"]


def test_maybe_scheduled_reports_isolates_job_errors(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    called: list[str] = []

    async def bad(now=None) -> bool:  # noqa: ARG001
        raise RuntimeError("daily boom")

    async def weekly(now=None) -> bool:  # noqa: ARG001
        called.append("weekly")
        return True

    async def usage(now=None) -> None:  # noqa: ARG001
        called.append("usage")

    monkeypatch.setattr(p, "_maybe_daily_summary", bad)
    monkeypatch.setattr(p, "_maybe_weekly_summary", weekly)
    monkeypatch.setattr(p, "_maybe_usage_push", usage)
    asyncio.run(p._maybe_scheduled_reports())
    assert called == ["weekly", "usage"]


def test_weekly_and_daily_summary_invalid_config_branches(
    tmp_path, monkeypatch
) -> None:
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {
            "weekly_summary_enable": True,
            "weekly_summary_time": "bad",
            "daily_summary_enable": True,
            "daily_summary_time": "bad",
        },
    )
    monday = datetime(2026, 12, 21, 9, 0)
    assert asyncio.run(p._maybe_weekly_summary(monday)) is False
    assert asyncio.run(p._maybe_daily_summary(datetime(2026, 12, 21, 9, 0))) is False

    p.config["weekly_summary_time"] = "09:00"
    p.config["weekly_summary_weekday"] = "bogus"
    sent: list[Any] = []

    async def fake_render(now: Any) -> tuple[str, str]:  # noqa: ARG001
        return "title", "body"

    async def fake_send(*args: Any, **kwargs: Any) -> None:  # noqa: ARG001
        sent.append(args)

    monkeypatch.setattr(p, "_render_weekly_summary", fake_render)
    monkeypatch.setattr(p, "_send_rendered", fake_send)
    assert asyncio.run(p._maybe_weekly_summary(monday)) is True
    assert len(sent) == 1


def test_undelivered_retry_base_invalid_value(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch, {"undelivered_retry_interval": "bad"})
    assert p._undelivered_retry_base() == 300


def test_flush_undelivered_skips_bad_items_and_keeps_without_notifiers(
    tmp_path, monkeypatch
) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    p.store.set_undelivered(["junk", 123])  # type: ignore[list-item]
    assert asyncio.run(p._flush_undelivered(force=True))["pending"] == 0

    p2 = make_plugin(tmp_path / "p2", monkeypatch)
    p2.store.set_undelivered(
        [{"event": "offline", "title": "t", "text": "b", "ts": 0, "attempts": 0}]
    )
    monkeypatch.setattr(p2, "_build_notifiers", lambda channel_filter=None: [])
    res = asyncio.run(p2._flush_undelivered())
    assert res["pending"] == 1


def test_flush_undelivered_records_dispatch_exception(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    p.store.set_undelivered(
        [{"event": "offline", "title": "t", "text": "b", "ts": time.time()}]
    )
    monkeypatch.setattr(
        p, "_build_notifiers", lambda channel_filter=None: [FakeNotifier()]
    )

    async def bad_dispatch(*args: Any, **kwargs: Any) -> Any:  # noqa: ARG001
        raise RuntimeError("dispatch failed")

    monkeypatch.setattr(watch_mod, "dispatch", bad_dispatch)
    res = asyncio.run(p._flush_undelivered(force=True))
    assert res == {"delivered": 0, "failed": 1, "expired": 0, "pending": 1}


def test_history_events_returns_empty_for_non_list(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    monkeypatch.setattr(p.store, "load", lambda: {"events": "not-a-list"})
    assert p._history_events() == []


def test_ensure_group_watcher_config_variants(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    assert p._ensure_group_watcher() is None

    p.config["check_group_events"] = True
    assert p._ensure_group_watcher() is None

    p.config["http_status_url"] = "http://127.0.0.1:3000/get_status"
    p.config["watch_groups"] = 123
    assert p._ensure_group_watcher() is None

    p.config["watch_groups"] = "10001, 10002"
    watcher = p._ensure_group_watcher()
    assert isinstance(watcher, GroupEventWatcher)
    assert p._ensure_group_watcher() is watcher


def test_check_group_events_empty_and_all_event_kinds(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    sent: list[tuple[Any, ...]] = []

    async def fake_send(*args: Any, **kwargs: Any) -> None:  # noqa: ARG001
        sent.append(args)

    class EmptyWatcher:
        async def check(self) -> list[dict[str, Any]]:
            return []

    monkeypatch.setattr(p, "_ensure_group_watcher", lambda: EmptyWatcher())
    monkeypatch.setattr(p, "_send_rendered", fake_send)
    asyncio.run(p._check_group_events())
    assert sent == []

    events = [
        {"kind": "group_gone", "group": "10001"},
        {"kind": "group_back", "group": "10001"},
        {"kind": "muted", "group": "10001", "until": 1700000000},
        {"kind": "unmuted", "group": "10001"},
        {"kind": "unknown-kind", "group": "10001"},
    ]

    class AllWatcher:
        async def check(self) -> list[dict[str, Any]]:
            return events

    monkeypatch.setattr(p, "_ensure_group_watcher", lambda: AllWatcher())
    asyncio.run(p._check_group_events())
    assert [item[0] for item in sent] == [
        "group:group_gone",
        "group:group_back",
        "group:muted",
        "group:unmuted",
    ]


# ----------------------------------------------------------------------
# platform_health：失败分支与飞书 token/bot 接口解析
# ----------------------------------------------------------------------
def test_sync_invoke_and_ws_closed_exception() -> None:
    assert asyncio.run(ph._invoke(lambda: 42, timeout=1.0)) == 42

    class EvilWS:
        @property
        def closed(self) -> bool:
            raise RuntimeError("cannot read closed")

    assert ph._ws_closed(EvilWS()) is True


def test_telegram_missing_client_method_and_no_id() -> None:
    class Inst:
        def get_client(self) -> Any:
            return SimpleNamespace()

    h = asyncio.run(ph.check_adapter_health(Inst(), "telegram", 1.0))
    assert h is not None and h.online is False
    assert "no get_me" in h.reason

    class Bot:
        async def get_me(self) -> Any:
            return SimpleNamespace(id=None)

    class Inst2:
        def get_client(self) -> Bot:
            return Bot()

    h2 = asyncio.run(ph.check_adapter_health(Inst2(), "telegram", 1.0))
    assert h2 is not None and h2.online is False
    assert "no id" in h2.reason


def test_discord_error_timeout_and_missing_branches() -> None:
    class BadReadyClient:
        user = None

        def is_ready(self) -> bool:
            raise RuntimeError("gateway broken")

    class BadInst:
        client = BadReadyClient()

    h = asyncio.run(ph.check_adapter_health(BadInst(), "discord", 1.0))
    assert h is not None and h.online is False and "is_ready failed" in h.reason

    class NoAppClient:
        user = None

        def is_ready(self) -> bool:
            return True

    class NoAppInst:
        client = NoAppClient()

    h2 = asyncio.run(ph.check_adapter_health(NoAppInst(), "discord", 1.0))
    assert h2 is not None and h2.online is False and "application_info" in h2.reason

    class SlowClient:
        user = None

        def is_ready(self) -> bool:
            return True

        async def application_info(self) -> Any:
            await asyncio.sleep(0.2)
            return SimpleNamespace(id=1, name="x")

    class SlowInst:
        client = SlowClient()

    h3 = asyncio.run(ph.check_adapter_health(SlowInst(), "discord", 0.02))
    assert h3 is not None and h3.online is False and "timeout" in h3.reason

    class ErrorClient:
        user = None

        def is_ready(self) -> bool:
            return True

        async def application_info(self) -> Any:
            raise RuntimeError("api down")

    class ErrorInst:
        client = ErrorClient()

    h4 = asyncio.run(ph.check_adapter_health(ErrorInst(), "discord", 1.0))
    assert h4 is not None and h4.online is False
    assert "application_info failed" in h4.reason

    class EmptyInfoClient:
        user = None

        def is_ready(self) -> bool:
            return True

        async def application_info(self) -> Any:
            return SimpleNamespace(id=None)

    class EmptyInfoInst:
        client = EmptyInfoClient()

    h5 = asyncio.run(ph.check_adapter_health(EmptyInfoInst(), "discord", 1.0))
    assert h5 is not None and h5.online is False and "no id" in h5.reason


def test_slack_missing_client_auth_and_timeout() -> None:
    h = asyncio.run(ph.check_adapter_health(SimpleNamespace(), "slack", 1.0))
    assert h is not None and h.online is False and "no get_client" in h.reason

    class NoAuthInst:
        def get_client(self) -> Any:
            return SimpleNamespace()

    h2 = asyncio.run(ph.check_adapter_health(NoAuthInst(), "slack", 1.0))
    assert h2 is not None and h2.online is False and "no auth_test" in h2.reason

    class SlowClient:
        async def auth_test(self) -> dict[str, Any]:
            await asyncio.sleep(0.2)
            return {"user_id": "U"}

    class SlowInst:
        def get_client(self) -> SlowClient:
            return SlowClient()

    h3 = asyncio.run(ph.check_adapter_health(SlowInst(), "slack", 0.02))
    assert h3 is not None and h3.online is False and "timeout" in h3.reason


def test_kook_missing_client_method_and_timeout() -> None:
    h = asyncio.run(ph.check_adapter_health(SimpleNamespace(), "kook", 1.0))
    assert h is not None and h.online is False and "no kook client" in h.reason

    class NoInfoClient:
        running = True
        ws = object()

    class NoInfoInst:
        client = NoInfoClient()

    h2 = asyncio.run(ph.check_adapter_health(NoInfoInst(), "kook", 1.0))
    assert h2 is not None and h2.online is False and "no get_bot_info" in h2.reason

    class SlowClient:
        running = True
        ws = object()
        bot_id = "k1"

        async def get_bot_info(self) -> None:
            await asyncio.sleep(0.2)

    class SlowInst:
        client = SlowClient()

    h3 = asyncio.run(ph.check_adapter_health(SlowInst(), "kook", 0.02))
    assert h3 is not None and h3.online is False and "timeout" in h3.reason


def _fake_lark_transport(
    monkeypatch: pytest.MonkeyPatch,
    token_payload: dict[str, Any],
    bot_payload: dict[str, Any],
) -> list[tuple[str, str, dict[str, Any] | None]]:
    requests: list[tuple[str, str, dict[str, Any] | None]] = []

    class FakeResponse:
        def __init__(self, payload: dict[str, Any]) -> None:
            self._payload = payload

        def json(self) -> dict[str, Any]:
            return self._payload

    class FakeClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:  # noqa: ARG002
            pass

        async def __aenter__(self) -> FakeClient:
            return self

        async def __aexit__(self, *args: Any) -> bool:  # noqa: ARG002
            return False

        async def post(
            self, url: str, json: dict[str, Any] | None = None
        ) -> FakeResponse:
            requests.append(("post", url, json))
            return FakeResponse(token_payload)

        async def get(
            self, url: str, headers: dict[str, str] | None = None
        ) -> FakeResponse:
            requests.append(("get", url, headers))
            return FakeResponse(bot_payload)

    monkeypatch.setattr(ph.httpx, "AsyncClient", FakeClient)
    return requests


def test_fetch_lark_bot_info_success_and_errors(monkeypatch) -> None:
    requests = _fake_lark_transport(
        monkeypatch,
        {"code": 0, "tenant_access_token": "tok"},
        {"code": 0, "bot": {"open_id": "ou_1", "app_name": "Bot"}},
    )
    assert asyncio.run(ph.fetch_lark_bot_info("feishu", "cli_1", "sec", 1.0)) == (
        "ou_1",
        "Bot",
    )
    assert requests[0][0] == "post" and requests[0][1].endswith(
        "/open-apis/auth/v3/tenant_access_token/internal"
    )
    assert requests[1][0] == "get"
    assert requests[1][2] == {"Authorization": "Bearer tok"}

    _fake_lark_transport(monkeypatch, {"code": 100, "msg": "bad app"}, {})
    with pytest.raises(RuntimeError, match="bad app"):
        asyncio.run(ph.fetch_lark_bot_info("feishu", "cli_1", "sec", 1.0))

    _fake_lark_transport(monkeypatch, {"code": 0}, {})
    with pytest.raises(RuntimeError, match="tenant_access_token"):
        asyncio.run(ph.fetch_lark_bot_info("feishu", "cli_1", "sec", 1.0))

    _fake_lark_transport(
        monkeypatch,
        {"code": 0, "tenant_access_token": "tok"},
        {"code": 500, "msg": "bot api down"},
    )
    with pytest.raises(RuntimeError, match="bot api down"):
        asyncio.run(ph.fetch_lark_bot_info("feishu", "cli_1", "sec", 1.0))

    _fake_lark_transport(
        monkeypatch,
        {"code": 0, "tenant_access_token": "tok"},
        {"code": 0, "bot": "not-a-dict"},
    )
    with pytest.raises(RuntimeError, match="bot"):
        asyncio.run(ph.fetch_lark_bot_info("feishu", "cli_1", "sec", 1.0))


def test_lark_timeout_and_missing_open_id(monkeypatch) -> None:
    class Inst:
        connection_mode = "webhook"
        appid = "cli_1"
        appsecret = "sec"
        domain = "feishu"

    async def timeout_fetch(*args: Any, **kwargs: Any) -> Any:  # noqa: ARG001
        raise asyncio.TimeoutError

    monkeypatch.setattr(ph, "fetch_lark_bot_info", timeout_fetch)
    h = asyncio.run(ph.check_adapter_health(Inst(), "lark", 1.0))
    assert h is not None and h.online is False and "timeout" in h.reason

    async def empty_fetch(*args: Any, **kwargs: Any) -> tuple[str, str]:  # noqa: ARG001
        return "", "Bot"

    monkeypatch.setattr(ph, "fetch_lark_bot_info", empty_fetch)
    h2 = asyncio.run(ph.check_adapter_health(Inst(), "lark", 1.0))
    assert h2 is not None and h2.online is False and "no open_id" in h2.reason


def test_dingtalk_missing_token_method_and_timeout() -> None:
    class NoTokenInst:
        client_ = None

    h = asyncio.run(ph.check_adapter_health(NoTokenInst(), "dingtalk", 1.0))
    assert h is not None and h.online is False and "no get_access_token" in h.reason

    class SlowInst:
        client_ = None

        async def get_access_token(self) -> str:
            await asyncio.sleep(0.2)
            return "tok"

    h2 = asyncio.run(ph.check_adapter_health(SlowInst(), "dingtalk", 0.02))
    assert h2 is not None and h2.online is False and "timeout" in h2.reason


def test_misskey_missing_methods_and_timeout() -> None:
    h = asyncio.run(ph.check_adapter_health(SimpleNamespace(), "misskey", 1.0))
    assert h is not None and h.online is False and "no get_client" in h.reason

    class NoUserInst:
        def get_client(self) -> Any:
            return SimpleNamespace()

    h2 = asyncio.run(ph.check_adapter_health(NoUserInst(), "misskey", 1.0))
    assert h2 is not None and h2.online is False and "no get_current_user" in h2.reason

    class SlowClient:
        async def get_current_user(self) -> dict[str, Any]:
            await asyncio.sleep(0.2)
            return {"id": "m1"}

    class SlowInst:
        def get_client(self) -> SlowClient:
            return SlowClient()

    h3 = asyncio.run(ph.check_adapter_health(SlowInst(), "misskey", 0.02))
    assert h3 is not None and h3.online is False and "timeout" in h3.reason


def test_check_adapter_health_catches_timeout_and_errors(monkeypatch) -> None:
    async def slow_checker(platform: Any, timeout: float) -> ph.AdapterHealth:  # noqa: ARG001
        raise asyncio.TimeoutError

    monkeypatch.setitem(ph._CHECKERS, "telegram", slow_checker)
    h = asyncio.run(ph.check_adapter_health(SimpleNamespace(), "telegram", 1.0))
    assert h is not None and h.online is False
    assert "telegram probe timeout" in h.reason

    async def broken_checker(platform: Any, timeout: float) -> ph.AdapterHealth:  # noqa: ARG001
        raise ValueError("unexpected")

    monkeypatch.setitem(ph._CHECKERS, "telegram", broken_checker)
    h2 = asyncio.run(ph.check_adapter_health(SimpleNamespace(), "telegram", 1.0))
    assert h2 is not None and h2.online is False
    assert "telegram probe error" in h2.reason


# ----------------------------------------------------------------------
# probe：解析 / HTTP 探活失败分支 / 通用服务探活
# ----------------------------------------------------------------------
def test_parse_endpoints_ports_and_service_targets() -> None:
    assert probe_mod._parse_endpoints([" http://a.test ", "http://a.test", ""]) == [
        "http://a.test"
    ]
    assert probe_mod._parse_endpoints(123) == []
    assert probe_mod._parse_ports(123) == list(probe_mod.DEFAULT_ONEBOT_HTTP_PORTS)

    raw = (
        "http://a.test/path；api=tcp://1.2.3.4:80；；"
        "bad=tcp://1.2.3.4:99999；bad-cmd=nope；tcp://1.2.3.4:81；"
        "dup=http://dup.test；dup=http://dup2.test"
    )
    specs, errors = probe_mod.parse_service_targets(raw)
    labels = [spec.label for spec in specs]
    assert "a.test" in labels
    assert "api" in labels and "1.2.3.4:81" in labels
    assert "dup" in labels
    assert any("端口" in err for err in errors)
    assert any("无法识别" in err for err in errors)
    assert any("名称重复" in err for err in errors)


def test_platform_probe_timeout_exception_and_stale_heartbeat(monkeypatch) -> None:
    probe = probe_mod.PlatformProbe(
        context=SimpleNamespace(get_platform_inst=lambda pid: None),
        platform_id="p",
        http_status_url="http://onebot.test/get_status",
        heartbeat_timeout=5,
        timeout=1.0,
    )

    async def timeout_probe() -> Any:
        raise asyncio.TimeoutError

    probe._probe_instance = timeout_probe  # type: ignore[method-assign]
    probe._probe_http = timeout_probe  # type: ignore[method-assign]
    probe.last_message_ts = time.time() - 100
    stale = asyncio.run(probe.probe())
    assert stale.ok is False and "heartbeat stale" in stale.reason

    async def error_probe() -> Any:
        raise RuntimeError("adapter broke")

    probe._probe_instance = error_probe  # type: ignore[method-assign]
    probe._probe_http = error_probe  # type: ignore[method-assign]
    probe.last_message_ts = 0.0
    failed = asyncio.run(probe.probe())
    assert failed.ok is False and "http probe error" in failed.reason


def test_platform_probe_instance_fallback_error_branches() -> None:
    class Ctx:
        def __init__(self, platform: Any) -> None:
            self.platform = platform

        def get_platform_inst(self, platform_id: str) -> Any:  # noqa: ARG002
            return self.platform

    class AdapterMeta:
        name = "aiocqhttp"

    base = SimpleNamespace(meta=lambda: AdapterMeta())
    probe = probe_mod.PlatformProbe(context=Ctx(base), platform_id="p", timeout=1.0)
    no_client = asyncio.run(probe._probe_instance())
    assert no_client.ok is False and "no get_client" in no_client.reason

    platform_no_action = SimpleNamespace(
        meta=lambda: AdapterMeta(), get_client=lambda: SimpleNamespace()
    )
    p2 = probe_mod.PlatformProbe(
        context=Ctx(platform_no_action), platform_id="p", timeout=1.0
    )
    no_action = asyncio.run(p2._probe_instance())
    assert no_action.ok is False and "no call_action" in no_action.reason

    class NonDictClient:
        async def call_action(self, action: str) -> Any:  # noqa: ARG002
            return ["not", "dict"]

    platform_non_dict = SimpleNamespace(
        meta=lambda: AdapterMeta(), get_client=lambda: NonDictClient()
    )
    p3 = probe_mod.PlatformProbe(
        context=Ctx(platform_non_dict), platform_id="p", timeout=1.0
    )
    non_dict = asyncio.run(p3._probe_instance())
    assert non_dict.ok is False and "non-dict" in non_dict.reason


def _patch_probe_httpx(monkeypatch, handler) -> None:
    class FakeClient:
        def __init__(self, *args: Any, **kwargs: Any) -> None:  # noqa: ARG002
            pass

        async def __aenter__(self) -> FakeClient:
            return self

        async def __aexit__(self, *args: Any) -> bool:  # noqa: ARG002
            return False

        async def get(self, url: str, headers: dict[str, str] | None = None) -> Any:
            result = handler(url, headers)
            if asyncio.iscoroutine(result):
                return await result
            return result

    monkeypatch.setattr(probe_mod.httpx, "AsyncClient", FakeClient)


def _response(status: int, payload: Any = None, json_error: Exception | None = None):
    def _json() -> Any:
        if json_error is not None:
            raise json_error
        return payload

    return SimpleNamespace(status_code=status, json=_json)


def test_probe_fetch_json_and_http_status_failures(monkeypatch) -> None:
    probe = probe_mod.PlatformProbe(
        context=SimpleNamespace(get_platform_inst=lambda pid: None),
        platform_id="p",
        http_status_url="http://onebot.test/get_status",
        timeout=1.0,
    )

    _patch_probe_httpx(monkeypatch, lambda url, headers: _response(401))
    with pytest.raises(RuntimeError, match="Token 校验失败"):
        asyncio.run(probe._fetch_json("http://onebot.test/get_login_info"))

    _patch_probe_httpx(monkeypatch, lambda url, headers: _response(500))
    with pytest.raises(RuntimeError, match="HTTP 500"):
        asyncio.run(probe._fetch_json("http://onebot.test/get_login_info"))

    _patch_probe_httpx(monkeypatch, lambda url, headers: _response(200, [1, 2]))
    with pytest.raises(ValueError, match="expected JSON object"):
        asyncio.run(probe._fetch_json("http://onebot.test/get_login_info"))

    _patch_probe_httpx(
        monkeypatch, lambda url, headers: _response(200, {"status": "ok"})
    )
    assert asyncio.run(probe._fetch_json("http://onebot.test/get_login_info")) == {
        "status": "ok"
    }

    _patch_probe_httpx(monkeypatch, lambda url, headers: _response(403))
    denied = asyncio.run(probe._probe_http())
    assert denied.ok is False and "Token 校验失败" in denied.reason

    _patch_probe_httpx(monkeypatch, lambda url, headers: _response(500))
    http_500 = asyncio.run(probe._probe_http())
    assert http_500.ok is False and "/get_status HTTP 500" in http_500.reason

    _patch_probe_httpx(
        monkeypatch,
        lambda url, headers: _response(200, None, ValueError("bad json")),
    )
    invalid_json = asyncio.run(probe._probe_http())
    assert invalid_json.ok is False and "invalid JSON" in invalid_json.reason

    _patch_probe_httpx(monkeypatch, lambda url, headers: _response(200, ["x"]))
    non_dict = asyncio.run(probe._probe_http())
    assert non_dict.ok is False and "non-dict" in non_dict.reason

    _patch_probe_httpx(
        monkeypatch,
        lambda url, headers: _response(200, {"data": {"good": True, "online": True}}),
    )
    online = asyncio.run(probe._probe_http())
    assert online.ok is True and online.detail == {"good": True, "online": True}


def test_apply_extra_checks_login_timeout_and_error(monkeypatch) -> None:
    probe = probe_mod.PlatformProbe(
        context=SimpleNamespace(get_platform_inst=lambda pid: None),
        platform_id="p",
        http_status_url="http://onebot.test/get_status",
        check_login_info=True,
        timeout=0.02,
    )
    probe._last_adapter = "aiocqhttp"

    async def slow_login() -> Any:
        await asyncio.sleep(0.2)
        return probe_mod.ProbeResult(ok=True, method="login")

    probe._check_login_info = slow_login  # type: ignore[method-assign]
    timed_out = asyncio.run(
        probe._apply_extra_checks(probe_mod.ProbeResult(ok=True, method="instance"))
    )
    assert timed_out.ok is False and "timed out" in timed_out.reason

    async def broken_login() -> Any:
        raise RuntimeError("login api down")

    probe._check_login_info = broken_login  # type: ignore[method-assign]
    failed = asyncio.run(
        probe._apply_extra_checks(probe_mod.ProbeResult(ok=True, method="instance"))
    )
    assert failed.ok is False and "get_login_info error" in failed.reason

    already_failed = probe_mod.ProbeResult(ok=False, method="instance")
    assert asyncio.run(probe._apply_extra_checks(already_failed)) is already_failed


def test_service_probe_http_and_tcp_paths(monkeypatch) -> None:
    http_probe = probe_mod.ServiceProbe(
        probe_mod.ServiceTargetSpec("api", "http", "http://service.test/health"),
        timeout=1.0,
    )
    _patch_probe_httpx(monkeypatch, lambda url, headers: _response(200, {"ok": True}))
    ok = asyncio.run(http_probe.probe())
    assert ok.ok is True and ok.method == "http_check"

    _patch_probe_httpx(monkeypatch, lambda url, headers: _response(503))
    bad = asyncio.run(http_probe.probe())
    assert bad.ok is False and "HTTP 503" in bad.reason

    def raising_handler(url: str, headers: Any) -> Any:  # noqa: ARG001
        raise RuntimeError("connection refused")

    _patch_probe_httpx(monkeypatch, raising_handler)
    errored = asyncio.run(http_probe.probe())
    assert errored.ok is False and "RuntimeError" in errored.reason

    class Writer:
        def close(self) -> None:
            pass

        async def wait_closed(self) -> None:
            raise OSError("close failed")

    async def fake_open_connection(host: str, port: int) -> Any:  # noqa: ARG001
        return object(), Writer()

    monkeypatch.setattr(probe_mod.asyncio, "open_connection", fake_open_connection)
    tcp_probe = probe_mod.ServiceProbe(
        probe_mod.ServiceTargetSpec("db", "tcp", "127.0.0.1:5432"), timeout=1.0
    )
    tcp_ok = asyncio.run(tcp_probe.probe())
    assert tcp_ok.ok is True and tcp_ok.method == "tcp_check"
