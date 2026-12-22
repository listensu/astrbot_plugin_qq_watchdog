"""第四轮扩展回归测试（第一/二/三梯队新增能力）。

覆盖：每日定时摘要、抖动抑制（flapping）、多级升级链、通用服务探活
（HTTP/TCP）、群事件检测（被移出群/被禁言）、更多推送渠道预设、
告警模板增强、/wd_check 配置自检、/wd_export 备份导出、Prometheus 指标、
视图 POST 操作接口。
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from astrbot.api.star import StarTools  # noqa: E402
from astrbot_plugin_qq_watchdog.group_watch import GroupEventWatcher  # noqa: E402
from astrbot_plugin_qq_watchdog.i18n import (  # noqa: E402
    AGGREGATE_FIELDS,
    ALERT_FIELDS,
    unknown_template_fields,
)
from astrbot_plugin_qq_watchdog.main import (  # noqa: E402
    QQWatchdogPlugin,
    _day_key,
    _parse_hhmm,
    _quiet_config_error,
)
from astrbot_plugin_qq_watchdog.notifiers.webhook import WebhookNotifier  # noqa: E402
from astrbot_plugin_qq_watchdog.probe import (  # noqa: E402
    ProbeResult,
    ServiceProbe,
    ServiceTargetSpec,
    parse_service_targets,
)
from astrbot_plugin_qq_watchdog.state_machine import WatchState  # noqa: E402


class FakeMeta:
    def __init__(self, pid: str, name: str) -> None:
        self.id = pid
        self.name = name


class FakeInst:
    def __init__(self, pid: str = "绘梨衣", name: str = "aiocqhttp") -> None:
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


class FakeEvent:
    unified_msg_origin = "webchat:FriendMessage:tester"

    def is_admin(self) -> bool:
        return True

    def plain_result(self, text: str) -> str:
        return text

    def get_platform_id(self) -> str:
        return "绘梨衣"


class FakeProbe:
    def __init__(
        self, ok: bool = True, reason: str = "", platform_id: str = ""
    ) -> None:
        self.platform_id = platform_id
        self.ok = ok
        self.reason = reason

    async def probe(self) -> ProbeResult:
        return ProbeResult(ok=self.ok, method="instance", reason=self.reason)


def make_plugin(
    tmp_path, monkeypatch, cfg: dict | None = None, ctx: FakeContext | None = None
) -> QQWatchdogPlugin:
    monkeypatch.setattr(
        StarTools, "get_data_dir", classmethod(lambda cls, n=None: tmp_path)
    )
    return QQWatchdogPlugin(ctx or FakeContext(), config=FakeConfig(cfg or {}))


def collect(plugin, method: str, event: FakeEvent | None = None, *args, **kwargs):
    async def run():
        fn = getattr(plugin, method)
        return [msg async for msg in fn(event or FakeEvent(), *args, **kwargs)]

    return asyncio.run(run())


# ----------------------------------------------------------------------
# 一、每日定时摘要
# ----------------------------------------------------------------------


def test_daily_summary_sends_once_per_day(tmp_path, monkeypatch) -> None:
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {"daily_summary_enable": True, "daily_summary_time": "09:00"},
    )
    sent: list[tuple] = []

    async def fake_send(event, title, body, target_label, **kwargs):  # noqa: ARG001
        sent.append((event, title, body, target_label))

    monkeypatch.setattr(p, "_send_rendered", fake_send)
    # 未到点不发
    assert asyncio.run(p._maybe_daily_summary(datetime(2026, 12, 19, 8, 59))) is False
    assert sent == []
    # 到点发一次
    assert asyncio.run(p._maybe_daily_summary(datetime(2026, 12, 19, 9, 0))) is True
    assert len(sent) == 1
    event, title, body, _label = sent[0]
    assert event == "daily"
    assert "每日摘要" in title
    assert p._primary_target in body
    # 同日再调用不重复
    assert asyncio.run(p._maybe_daily_summary(datetime(2026, 12, 19, 10, 0))) is False
    assert len(sent) == 1
    assert p.store.get_meta().get("daily_summary_date") == "2026-12-19"


def test_daily_summary_disabled_by_default(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    assert asyncio.run(p._maybe_daily_summary(datetime(2026, 12, 19, 23, 0))) is False


def test_render_daily_summary_contains_uptime(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    now_dt = datetime.now()
    ykey = _day_key(now_dt.timestamp() - 86400)
    day = {
        "offline_count": 1,
        "offline_seconds": 3600.0,
        "max_offline_seconds": 3600.0,
        "recover_count": 1,
        "recover_sum_seconds": 3600.0,
    }
    p.store.set_stats({"targets": {p._primary_target: {"days": {ykey: day}}}})
    title, body = asyncio.run(p._render_daily_summary(now_dt))
    assert "每日摘要" in title
    assert "可用率" in body
    assert "掉线 1 次" in body
    assert "95.83%" in body  # 86400-3600 / 86400


# ----------------------------------------------------------------------
# 二、抖动抑制（flapping）
# ----------------------------------------------------------------------


def test_flapping_merges_repeated_offline_and_delays_recovery(
    tmp_path, monkeypatch
) -> None:
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {
            "offline_threshold": 1,
            "online_threshold": 1,
            "alert_cooldown": 0,
            "flap_window": 60,
            "flap_hits": 3,
        },
    )
    p.probe = FakeProbe(ok=False, reason="down")
    emitted: list[str] = []

    async def fake_emit(ev: str, **kwargs) -> None:  # noqa: ARG001
        emitted.append(ev)

    monkeypatch.setattr(p, "_emit_alert", fake_emit)

    asyncio.run(p._run_probe_cycle())  # 1st offline
    p.probe = FakeProbe(ok=True)
    asyncio.run(p._run_probe_cycle())  # recover
    p.probe = FakeProbe(ok=False)
    asyncio.run(p._run_probe_cycle())  # 2nd offline
    p.probe = FakeProbe(ok=True)
    asyncio.run(p._run_probe_cycle())  # recover
    assert emitted == ["offline", "recover", "offline", "recover"]

    p.probe = FakeProbe(ok=False)
    asyncio.run(p._run_probe_cycle())  # 3rd offline within window -> flap
    assert emitted[-1] == "flap"
    assert p.sm.snapshot.flapping is True
    assert p.sm.snapshot.flap_count == 3

    p.probe = FakeProbe(ok=True)
    asyncio.run(p._run_probe_cycle())  # recovery suppressed while flapping
    assert emitted[-1] == "flap"
    assert p.sm.snapshot.flap_recover_ts > 0

    # 稳定在线超过窗口后补发一次恢复并清零
    p.sm.snapshot.flap_recover_ts = time.time() - 120
    asyncio.run(p._run_probe_cycle())
    assert emitted[-1] == "recover"
    assert p.sm.snapshot.flapping is False
    assert p.sm.snapshot.flap_count == 0


def test_flapping_disabled_keeps_normal_alerts(tmp_path, monkeypatch) -> None:
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {"offline_threshold": 1, "online_threshold": 1, "alert_cooldown": 0},
    )
    p.probe = FakeProbe(ok=False, reason="down")
    emitted: list[str] = []

    async def fake_emit(ev: str, **kwargs) -> None:  # noqa: ARG001
        emitted.append(ev)

    monkeypatch.setattr(p, "_emit_alert", fake_emit)
    for _ in range(3):
        asyncio.run(p._run_probe_cycle())
        p.probe = FakeProbe(ok=True)
        asyncio.run(p._run_probe_cycle())
        p.probe = FakeProbe(ok=False)
    assert "flap" not in emitted
    assert emitted.count("offline") == 3


# ----------------------------------------------------------------------
# 三、多级升级链
# ----------------------------------------------------------------------


def test_multi_stage_escalation(tmp_path, monkeypatch) -> None:
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {
            "offline_threshold": 1,
            "online_threshold": 1,
            "alert_cooldown": 0,
            "repeat_alert_interval": 0,
            "escalate_stages": ["60:webhook", "300:email,platform"],
        },
    )
    p.probe = FakeProbe(ok=False, reason="down")
    emitted: list[tuple[str, dict]] = []

    async def fake_emit(ev: str, **kwargs) -> None:
        emitted.append((ev, kwargs))

    monkeypatch.setattr(p, "_emit_alert", fake_emit)
    asyncio.run(p._run_probe_cycle())
    assert [e for e, _ in emitted] == ["offline"]

    p.sm.snapshot.offline_since = time.time() - 100
    asyncio.run(p._run_probe_cycle())
    assert [e for e, _ in emitted] == ["offline", "escalate"]
    assert emitted[-1][1].get("channels") == ["webhook"]
    assert p.sm.snapshot.escalate_level == 1

    p.sm.snapshot.offline_since = time.time() - 400
    asyncio.run(p._run_probe_cycle())
    assert [e for e, _ in emitted] == ["offline", "escalate", "escalate"]
    assert emitted[-1][1].get("channels") == ["email", "platform"]
    assert p.sm.snapshot.escalate_level == 2

    asyncio.run(p._run_probe_cycle())  # 已到最高级，不重复
    assert len(emitted) == 3


def test_escalate_stages_parse_errors(tmp_path, monkeypatch) -> None:
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {"escalate_stages": ["abc", "0:webhook", "120:email"]},
    )
    stages, errors = p._parse_escalate_stages()
    assert stages == [(120, ["email"])]
    assert len(errors) == 2


# ----------------------------------------------------------------------
# 四、通用服务探活（ServiceProbe）
# ----------------------------------------------------------------------


def test_parse_service_targets_variants() -> None:
    specs, errors = parse_service_targets(
        [
            "api=http://127.0.0.1:8080/health",
            "db=tcp://127.0.0.1:5432",
            "127.0.0.1:25",
            "baditem",
            "x=tcp://host:99999",
        ]
    )
    assert [(s.label, s.kind) for s in specs] == [
        ("api", "http"),
        ("db", "tcp"),
        ("127.0.0.1:25", "tcp"),
    ]
    assert len(errors) == 2


def test_service_probe_http_ok_and_timeout(monkeypatch) -> None:
    spec = ServiceTargetSpec("api", "http", "http://example.test/health")
    probe = ServiceProbe(spec, timeout=0.05)

    async def fake_ok(self):  # noqa: ANN001, ARG001
        return ProbeResult(ok=True, method="http_check")

    monkeypatch.setattr(ServiceProbe, "_probe_http", fake_ok)
    res = asyncio.run(probe.probe())
    assert res.ok is True and res.method == "http_check"

    async def fake_slow(self):  # noqa: ANN001, ARG001
        await asyncio.sleep(0.3)
        return ProbeResult(ok=True, method="http_check")

    monkeypatch.setattr(ServiceProbe, "_probe_http", fake_slow)
    res2 = asyncio.run(probe.probe())
    assert res2.ok is False and "timeout" in res2.reason


def test_service_probe_tcp_connect_and_refuse() -> None:
    async def run_ok() -> ProbeResult:
        server = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        probe = ServiceProbe(
            ServiceTargetSpec("svc", "tcp", f"127.0.0.1:{port}"), timeout=1.0
        )
        try:
            return await probe.probe()
        finally:
            server.close()
            await server.wait_closed()

    res = asyncio.run(run_ok())
    assert res.ok is True and res.method == "tcp_check"

    async def run_fail() -> ProbeResult:
        server = await asyncio.start_server(lambda r, w: w.close(), "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        server.close()
        await server.wait_closed()
        probe = ServiceProbe(
            ServiceTargetSpec("closed", "tcp", f"127.0.0.1:{port}"), timeout=0.5
        )
        return await probe.probe()

    res2 = asyncio.run(run_fail())
    assert res2.ok is False and res2.method == "tcp_check"


def test_plugin_service_targets_join_monitoring(tmp_path, monkeypatch) -> None:
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {
            "service_targets": [
                "api=http://example.test/health",
                "smtp=tcp://127.0.0.1:25",
            ]
        },
    )
    assert p._targets == [p._primary_target, "api", "smtp"]
    assert isinstance(p._extra_probes["api"], ServiceProbe)
    assert p._resolve_platform_id("api") == "api"

    async def fake_probe(self):  # noqa: ANN001, ARG001
        return ProbeResult(ok=True, method="http_check")

    monkeypatch.setattr(ServiceProbe, "probe", fake_probe)
    text = "\n".join(collect(p, "cmd_probe", FakeEvent(), "api"))
    assert "在线" in text
    assert "HTTP 健康检查" in text
    assert "api" in text


# ----------------------------------------------------------------------
# 五、更多推送渠道预设
# ----------------------------------------------------------------------


def test_webhook_additional_presets() -> None:
    title, text = "标题", "正文"

    discord = WebhookNotifier("https://discord.test/hook", webhook_type="discord")
    url, body, _h = discord.build_request(title, text)
    assert url == "https://discord.test/hook"
    assert title in body["content"] and text in body["content"]

    slack = WebhookNotifier("https://slack.test/hook", webhook_type="slack")
    _url, body, _h = slack.build_request(title, text)
    assert title in body["text"] and text in body["text"]

    tg = WebhookNotifier(
        "https://api.telegram.org/botT/sendMessage",
        secret="12345",
        webhook_type="telegram",
    )
    _url, body, _h = tg.build_request(title, text)
    assert body["chat_id"] == "12345"
    assert text in body["text"]

    gotify = WebhookNotifier(
        "https://gotify.test/message", secret="appkey", webhook_type="gotify"
    )
    _url, body, headers = gotify.build_request(title, text)
    assert headers["X-Gotify-Key"] == "appkey"
    assert body["title"] == title and body["message"] == text

    ntfy = WebhookNotifier("https://ntfy.sh/topic", webhook_type="ntfy")
    _url, payload, headers = ntfy.build_request(title, text)
    assert isinstance(payload, str) and text in payload
    assert headers["Content-Type"].startswith("text/plain")

    # 未知类型回退 generic
    unknown = WebhookNotifier("https://x.test/h", webhook_type="nope")
    assert unknown.webhook_type == "generic"


# ----------------------------------------------------------------------
# 六、告警模板增强
# ----------------------------------------------------------------------


def test_template_fields_helper() -> None:
    assert unknown_template_fields("hi {target} {oops} {oops}") == ["oops"]
    assert unknown_template_fields("{lines} {target}", AGGREGATE_FIELDS) == ["target"]
    assert unknown_template_fields("plain text") == []
    assert unknown_template_fields("{unclosed") == ["<invalid>"]
    assert "flap_count" in ALERT_FIELDS


def test_custom_templates_per_event(tmp_path, monkeypatch) -> None:
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {
            "repeat_template": "重复 {target} {duration}",
            "escalate_template": "升级{level} {target}",
            "flap_template": "抖动{flap_count} {flap_window}",
        },
    )
    _t, body = asyncio.run(
        p._render_alert("repeat", target="A", failures=2, reason="x", duration=125)
    )
    assert body == "重复 A 2 分钟 5 秒"
    _t, body2 = asyncio.run(p._render_alert("escalate", target="A", level=2))
    assert body2 == "升级2 A"
    _t, body3 = asyncio.run(p._render_alert("flap", target="A", flap_count=3))
    assert body3.startswith("抖动3 ")


def test_custom_aggregate_template_and_bad_placeholder_fallback(
    tmp_path, monkeypatch
) -> None:
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {"watch_targets": ["A", "B"], "aggregate_template": "汇总{n}：{lines}"},
    )
    items = [("offline", "A", p.sm), ("offline", "B", p._extra_sms["B"])]
    _t, body = asyncio.run(p._render_aggregate_alert("offline", items))
    assert body.startswith("汇总2：")
    assert "A" in body and "B" in body

    p2 = make_plugin(
        tmp_path,
        monkeypatch,
        {"repeat_template": "坏模板 {no_such_field}"},
    )
    _t, fallback = asyncio.run(p2._render_alert("repeat", target="A"))
    assert "持续离线提醒" in fallback


# ----------------------------------------------------------------------
# 七、群事件检测
# ----------------------------------------------------------------------


def test_group_event_watcher_gone_back_and_mute() -> None:
    state = {
        "groups": [{"group_id": 10001}, {"group_id": 10002}],
        "shutdown": 0,
    }

    async def fake_fetch(action, params=None):  # noqa: ARG001
        if action == "get_group_list":
            return state["groups"]
        if action == "get_login_info":
            return {"user_id": 999}
        if action == "get_group_member_info":
            return {"shutdown_time": state["shutdown"]}
        return None

    watcher = GroupEventWatcher(
        "http://onebot.test/get_status",
        ["10001"],
        fetch=fake_fetch,
        timeout=1.0,
    )
    assert asyncio.run(watcher.check(now=1000.0)) == []  # 基线

    state["groups"] = [{"group_id": 10002}]
    ev = asyncio.run(watcher.check(now=1001.0))
    assert ev == [{"kind": "group_gone", "group": "10001"}]
    assert asyncio.run(watcher.check(now=1002.0)) == []  # 不重复告警

    state["groups"] = [{"group_id": 10001}, {"group_id": 10002}]
    ev = asyncio.run(watcher.check(now=1003.0))
    assert ev == [{"kind": "group_back", "group": "10001"}]

    state["shutdown"] = 2000
    ev = asyncio.run(watcher.check(now=1004.0))
    assert ev == [{"kind": "muted", "group": "10001", "until": 2000}]
    assert asyncio.run(watcher.check(now=1005.0)) == []

    state["shutdown"] = 0
    ev = asyncio.run(watcher.check(now=1006.0))
    assert ev == [{"kind": "unmuted", "group": "10001"}]


def test_plugin_group_event_alert_dispatch(tmp_path, monkeypatch) -> None:
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {
            "check_group_events": True,
            "http_status_url": "http://onebot.test/get_status",
            "watch_groups": ["10001"],
        },
    )

    class FakeWatcher:
        async def check(self, now=None):  # noqa: ARG002
            return [{"kind": "group_gone", "group": "10001"}]

    monkeypatch.setattr(p, "_ensure_group_watcher", lambda: FakeWatcher())
    sent: list[tuple] = []

    async def fake_send(event, title, body, target_label, **kwargs):  # noqa: ARG001
        sent.append((event, title, body, target_label))

    monkeypatch.setattr(p, "_send_rendered", fake_send)
    asyncio.run(p._check_group_events())
    assert len(sent) == 1
    event, title, body, label = sent[0]
    assert event == "group:group_gone"
    assert "10001" in title and "10001" in body
    assert label == "group:10001"


# ----------------------------------------------------------------------
# 八、/wd_check 配置自检
# ----------------------------------------------------------------------


def test_config_check_passes_for_good_config(tmp_path, monkeypatch) -> None:
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {
            "watch_target": "aiocqhttp",
            "webhook_enable": True,
            "webhook_url": "https://example.test/hook",
            "service_targets": ["api=http://example.test/health"],
            "escalate_stages": ["300:webhook"],
            "daily_summary_time": "08:00",
            "quiet_hours": "23:00-07:00",
        },
    )
    text = "\n".join(collect(p, "cmd_check"))
    assert "配置自检通过" in text


def test_config_check_reports_all_problems(tmp_path, monkeypatch) -> None:
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {
            "watch_target": "missing-target",
            "service_targets": ["broken-item"],
            "alert_template": "hi {oops}",
            "escalate_stages": ["not-a-stage"],
            "daily_summary_time": "99:99",
            "quiet_hours": "25:00-26:00",
        },
    )
    text = "\n".join(collect(p, "cmd_check"))
    assert "配置自检" in text
    assert "missing-target" in text
    assert "broken-item" in text
    assert "alert_template" in text and "oops" in text
    assert "escalate_stages" in text
    assert "daily_summary_time" in text
    assert "quiet_hours" in text
    assert "未启用任何可用的告警渠道" in text


def test_parse_hhmm_and_quiet_validation() -> None:
    assert _parse_hhmm("08:30") == (8, 30)
    assert _parse_hhmm("24:00") is None
    assert _parse_hhmm("bad") is None
    assert _quiet_config_error("23:00-07:00,12:00-13:30") == ""
    assert _quiet_config_error("12:00-13:30, nope") == "nope"


# ----------------------------------------------------------------------
# 九、/wd_export 脱敏导出
# ----------------------------------------------------------------------


def test_export_writes_sanitized_backup(tmp_path, monkeypatch) -> None:
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {
            "email_password": "super-secret-authcode",
            "webhook_secret": "hook-secret-value",
        },
    )
    p.store.append_event(
        {
            "kind": "probe",
            "target": p._primary_target,
            "ok": True,
            "method": "instance",
            "reason": "",
            "state": "ONLINE",
            "changed": True,
        }
    )
    text = "\n".join(collect(p, "cmd_export"))
    assert "已导出备份" in text
    files = list((tmp_path / "exports").glob("watchdog-export-*.json"))
    assert len(files) == 1
    raw = files[0].read_text(encoding="utf-8")
    assert "super-secret-authcode" not in raw
    assert "hook-secret-value" not in raw
    data = json.loads(raw)
    assert "exported_at" in data and "settings" in data
    assert p._primary_target in data["targets"]
    assert data["events"]
    assert data["settings"]["watch_target"]


# ----------------------------------------------------------------------
# 十、视图操作接口与 Prometheus 指标
# ----------------------------------------------------------------------


def test_dashboard_actions(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    p.probe = FakeProbe(ok=True, reason="")

    res = asyncio.run(p._dashboard_action({"action": "probe"}))
    assert res["ok"] is True
    assert res["target"] == p._primary_target
    assert res["online"] is True
    assert "elapsed_ms" in res

    p.sm.snapshot.state = WatchState.OFFLINE.value
    res_ack = asyncio.run(p._dashboard_action({"action": "ack"}))
    assert res_ack["acked"] == [p._primary_target]
    assert p.sm.snapshot.acked is True

    res_mute = asyncio.run(p._dashboard_action({"action": "mute", "minutes": 30}))
    assert res_mute["minutes"] == 30
    assert p.sm.is_muted() is True

    sent: list[str] = []

    async def fake_send(event, title, body, target_label, **kwargs):  # noqa: ARG001
        sent.append(event)

    monkeypatch.setattr(p, "_send_rendered", fake_send)
    res_test = asyncio.run(p._dashboard_action({"action": "test"}))
    assert res_test["ok"] is True
    assert sent == ["test"]

    bad = asyncio.run(p._dashboard_action({"action": "nope"}))
    assert bad["ok"] is False


def test_metrics_text_exposition(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    text = p._metrics_text()
    assert "# TYPE astrbot_watchdog_target_state gauge" in text
    assert f'astrbot_watchdog_target_state{{target="{p._primary_target}"}} 0' in text
    assert "astrbot_watchdog_undelivered 0" in text
    assert "astrbot_watchdog_enabled 1" in text
    assert text.endswith("\n")


# ----------------------------------------------------------------------
# 十一、/wd_check：QQ 官方平台会话群场景 / msg_id 缓存检查
# ----------------------------------------------------------------------


def test_config_check_qq_group_scene_missing(tmp_path, monkeypatch) -> None:
    inst = FakeInst(pid="qq_official", name="qq_official")
    inst._session_scene = {}
    inst._session_last_message_id = {}
    inst._allow_group_proactive_send = True
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {
            "watch_target": "qq_official",
            "platform_enable": True,
            "platform_channel": "qq_official",
            "platform_umo": "qq_official:GroupMessage:GROUPOPENID",
        },
        FakeContext([inst]),
    )
    text = "\n".join(collect(p, "cmd_check"))
    assert "QQ 官方群会话" in text
    assert "未就绪" in text
    assert "scene=—" in text
    assert "已缓存 msg_id：否" in text


def test_config_check_qq_group_scene_ready(tmp_path, monkeypatch) -> None:
    inst = FakeInst(pid="qq_official", name="qq_official")
    inst._session_scene = {"GROUPOPENID": "group"}
    inst._session_last_message_id = {}
    inst._allow_group_proactive_send = True
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {
            "watch_target": "qq_official",
            "platform_enable": True,
            "platform_channel": "qq_official",
            "platform_umo": "qq_official:GroupMessage:GROUPOPENID",
        },
        FakeContext([inst]),
    )
    # 当前适配器在 scene=="group" 且允许群主动推送时不要求 msg_id，不应误报。
    assert "配置自检通过" in "\n".join(collect(p, "cmd_check"))


def test_config_check_qq_friend_needs_no_cache(tmp_path, monkeypatch) -> None:
    inst = FakeInst(pid="qq_official", name="qq_official")
    inst._session_scene = {}
    inst._session_last_message_id = {}
    inst._allow_group_proactive_send = True
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {
            "watch_target": "qq_official",
            "platform_enable": True,
            "platform_channel": "qq_official",
            "platform_umo": "qq_official:FriendMessage:USEROPENID",
        },
        FakeContext([inst]),
    )
    assert "配置自检通过" in "\n".join(collect(p, "cmd_check"))


def test_config_check_qq_platform_channel_needs_umo(tmp_path, monkeypatch) -> None:
    inst = FakeInst(pid="qq_official", name="qq_official")
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {
            "watch_target": "qq_official",
            "platform_enable": True,
            "platform_channel": "qq_official",
        },
        FakeContext([inst]),
    )
    text = "\n".join(collect(p, "cmd_check"))
    assert "未绑定会话" in text
    assert "/wd_bind qq_official" in text

    # 非法 UMO 格式
    p2 = make_plugin(
        tmp_path,
        monkeypatch,
        {
            "watch_target": "qq_official",
            "platform_enable": True,
            "platform_channel": "qq_official",
            "platform_umo": "bad-umo",
        },
        FakeContext([inst]),
    )
    assert "UMO 格式无效" in "\n".join(collect(p2, "cmd_check"))


def test_config_check_qq_group_instance_missing(tmp_path, monkeypatch) -> None:
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {
            "watch_target": "aiocqhttp",
            "platform_enable": True,
            "platform_channel": "qq_official",
            "platform_umo": "qqbot:GroupMessage:GROUPOPENID",
        },
        FakeContext([FakeInst(pid="other", name="aiocqhttp")]),
    )
    text = "\n".join(collect(p, "cmd_check"))
    assert "未找到 UMO 平台 'qqbot'" in text


# ----------------------------------------------------------------------
# 十一、视图设置接口（状态看板「设置」页）
# ----------------------------------------------------------------------


def test_settings_payload_and_route(tmp_path, monkeypatch) -> None:
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {
            "email_password": "app-secret",
            "watch_target": "mybot",
            "channel_order": ["email", "webhook", "platform"],
        },
    )
    payload = p._settings_payload()
    items = payload["schema"]
    assert items["channel_order"]["type"] == "list"
    assert items["channel_order"]["options"] == [
        "email",
        "webhook",
        "platform",
        "wecom",
        "dingtalk",
        "bark",
        "serverchan",
        "telegram",
    ]
    assert items["channel_order"]["labels"] == [
        "邮件",
        "Webhook",
        "平台会话",
        "企业微信",
        "钉钉",
        "Bark",
        "Server酱",
        "Telegram",
    ]
    # 推荐默认：平台会话（官方机器人）优先，邮件兜底。
    assert items["channel_order"]["default"] == ["platform", "email", "webhook"]
    assert "platform" in items["channel_order"]["hint"]
    assert "platform" in items["platform_enable"]["hint"]
    # 最优默认：持续提醒 30 分钟、抖动抑制 5 分钟、夜间静默、升级渠道随主渠道。
    assert items["repeat_alert_interval"]["default"] == 1800
    assert items["flap_window"]["default"] == 300
    assert items["quiet_hours"]["default"] == "23:00-07:00"
    assert items["escalate_channels"]["default"] == ["platform", "email"]
    assert items["email_password"]["secret"] is True
    assert payload["config"]["email_password"] == ""
    assert payload["secret_set"]["email_password"] is True
    assert payload["config"]["watch_target"] == "mybot"

    p._register_web_api()
    routes = {r[0]: r for r in p.context.registered_web_apis}
    route, handler, methods, _desc = routes["/astrbot_plugin_qq_watchdog/settings"]
    assert route == "/astrbot_plugin_qq_watchdog/settings"
    assert handler == p._web_settings
    assert set(methods) == {"GET", "POST"}


def test_save_settings_applies_and_rebuilds(tmp_path, monkeypatch) -> None:
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {
            "watch_target": "old",
            "channel_order": ["email", "webhook", "platform"],
            "email_password": "old-secret",
            "probe_interval": 30,
        },
    )
    res = asyncio.run(
        p._save_settings(
            {
                "watch_target": "newbot",
                "watch_targets": ["a", "b"],
                "service_targets": ["svc1=tcp://127.0.0.1:1"],
                "probe_interval": "45",
                "enabled": True,
                "channel_order": ["platform", "email"],
                "email_password": "",
                "unknown_key": "ignored",
                "quiet_hours": 123,
            }
        )
    )
    assert res["ok"] is True
    assert p.config["watch_target"] == "newbot"
    assert p.config["watch_targets"] == ["a", "b"]
    assert p.config["probe_interval"] == 45
    # 选项型列表按 schema 顺序归一；空授权码保持原值；未知字段忽略；字符串数字强转
    assert p.config["channel_order"] == ["email", "platform"]
    assert p.config["email_password"] == "old-secret"
    assert "unknown_key" not in p.config
    assert p.config["quiet_hours"] == "123"
    assert p.config["_saved"] is True
    # 运行期对象已重建：目标列表、主目标、服务目标与探活器
    assert p._targets == ["a", "b", "svc1"]
    assert p._primary_target == "a"
    assert p.probe is not None
    assert [item["target"] for item in res["dashboard"]["targets"]] == [
        "a",
        "b",
        "svc1",
    ]
    assert res["settings"]["config"]["email_password"] == ""
    assert res["settings"]["secret_set"]["email_password"] is True


def test_save_settings_rejects_invalid_values(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    bad_int = asyncio.run(p._save_settings({"probe_interval": "abc"}))
    assert bad_int["ok"] is False
    assert "probe_interval" in bad_int["error"]
    bad_option = asyncio.run(p._save_settings({"dispatch_mode": "bogus"}))
    assert bad_option["ok"] is False
    bad_list = asyncio.run(p._save_settings({"channel_order": ["qq_official"]}))
    assert bad_list["ok"] is False
    assert "qq_official" in bad_list["error"]
    assert p.config.get("_saved") is None


def test_save_settings_drops_invalid_list_options(tmp_path, monkeypatch) -> None:
    """含逗号的脏值（如 qq_official,webchat）与合法选项混合提交：丢弃脏值、保存其余。"""
    p = make_plugin(tmp_path, monkeypatch, {"channel_order": ["email", "webhook"]})
    res = asyncio.run(
        p._save_settings(
            {
                "channel_order": ["qq_official,webchat", "platform", "email"],
                "escalate_channels": "webhook,platform",
            }
        )
    )
    assert res["ok"] is True
    # 单元素内逗号被拆开；脏值丢弃；按 schema 顺序归一
    assert p.config["channel_order"] == ["email", "platform"]
    assert res["dropped"]["channel_order"] == ["qq_official", "webchat"]
    assert p.config["escalate_channels"] == ["webhook", "platform"]
    assert p.config["_saved"] is True


def test_save_settings_rejects_all_invalid_list_options(tmp_path, monkeypatch) -> None:
    """全部为非法选项时不静默清空，报错并列出可选值。"""
    p = make_plugin(tmp_path, monkeypatch, {"channel_order": ["email", "webhook"]})
    res = asyncio.run(p._save_settings({"channel_order": ["qq_official,webchat"]}))
    assert res["ok"] is False
    assert "qq_official" in res["error"]
    assert "email" in res["error"]
    assert p.config["channel_order"] == ["email", "webhook"]
    assert p.config.get("_saved") is None


def test_settings_payload_filters_invalid_list_values(tmp_path, monkeypatch) -> None:
    """payload 只回传合法选项，历史污染值不再显示给前端（配置本身不动）。"""
    dirty = ["qq_official", "email", "webchat", "platform"]
    p = make_plugin(tmp_path, monkeypatch, {"channel_order": list(dirty)})
    payload = p._settings_payload()
    assert payload["config"]["channel_order"] == ["email", "platform"]
    assert p.config["channel_order"] == dirty
