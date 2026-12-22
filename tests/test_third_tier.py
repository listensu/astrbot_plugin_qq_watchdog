"""第三梯队/升级功能回归测试。

覆盖：静默规则增强（多段/星期/节假日）、ACK 与升级链、多目标聚合、
可用率报告 /wd_report、诊断包 /wd_diag、登录态与群活跃度探活、
告警按钮交互、插件视图数据接口、个人推送预设。
"""

from __future__ import annotations

import asyncio
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from astrbot.api.star import StarTools  # noqa: E402
from astrbot_plugin_qq_watchdog.i18n import format_duration  # noqa: E402
from astrbot_plugin_qq_watchdog.main import (  # noqa: E402
    QQWatchdogPlugin,
    _day_key,
    _in_quiet_hours,
    _is_quiet_now,
    _parse_weekdays,
)
from astrbot_plugin_qq_watchdog.notifiers.platform import PlatformNotifier  # noqa: E402
from astrbot_plugin_qq_watchdog.notifiers.webhook import WebhookNotifier  # noqa: E402
from astrbot_plugin_qq_watchdog.probe import PlatformProbe  # noqa: E402
from astrbot_plugin_qq_watchdog.probe import ProbeResult  # noqa: E402
from astrbot_plugin_qq_watchdog.state_machine import WatchState  # noqa: E402


class FakeInst:
    def __init__(self, pid: str = "绘梨衣", name: str = "aiocqhttp") -> None:
        self._meta = type("M", (), {"id": pid, "name": name})()

    def meta(self):
        return self._meta

    def get_client(self):
        return self


class FakeClientInst(FakeInst):
    async def call_action(self, action: str):
        if action == "get_status":
            return {"good": True, "online": True}
        return {}


class FakeContext:
    def __init__(self, insts: list | None = None) -> None:
        self.platform_manager = type("PM", (), {"platform_insts": insts or []})()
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


class ButtonEvent(FakeEvent):
    def __init__(self, data: dict | None = None, gid: str = "") -> None:
        self._data = data or {}
        self._gid = gid

    def get_button_interaction(self):
        return type("I", (), {"data": self._data})()

    def get_group_id(self) -> str:
        return self._gid


class FakeProbe:
    def __init__(self, ok: bool = True, reason: str = "") -> None:
        self.platform_id = ""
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
# 一、静默规则增强
# ----------------------------------------------------------------------


def test_quiet_hours_supports_multiple_ranges() -> None:
    now = datetime(2026, 12, 19, 12, 30)
    assert _in_quiet_hours("23:00-07:00,12:00-13:30", now) is True
    assert _in_quiet_hours("23:00-07:00；12:00-13:30", now) is True
    assert _in_quiet_hours("23:00-07:00,13:31-14:00", now) is False
    assert _in_quiet_hours("bad-format", now) is False
    assert _in_quiet_hours("", now) is False


def test_quiet_weekdays_and_dates() -> None:
    assert _parse_weekdays(["mon", "FRI", "7", "nope"]) == {0, 4, 6}
    # 2026-12-19 是周六
    sat = datetime(2026, 12, 19, 12, 0)
    assert sat.weekday() == 5
    quiet = "12:00-13:00"
    assert _is_quiet_now(quiet, ["mon", "tue"], [], sat) is False
    assert _is_quiet_now(quiet, ["sat"], [], sat) is True
    assert _is_quiet_now(quiet, [], ["12-19"], sat) is True
    assert _is_quiet_now(quiet, [], ["2026-12-19"], sat) is True
    afternoon = datetime(2026, 12, 19, 15, 0)
    assert _is_quiet_now(quiet, [], ["01-01"], afternoon) is False
    # 指定星期但不在静默时段：仍未静默
    assert _is_quiet_now("23:00-23:30", ["sat"], [], sat) is False


def test_plugin_quiet_now_uses_config(tmp_path, monkeypatch) -> None:
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {"quiet_hours": "23:00-07:00", "quiet_dates": ["12-19"]},
    )
    assert p._quiet_now(datetime(2026, 12, 19, 12, 0)) is True
    assert p._quiet_now(datetime(2026, 12, 18, 12, 0)) is False


# ----------------------------------------------------------------------
# 二、ACK 与升级链
# ----------------------------------------------------------------------


def test_escalate_due_rules(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch, {"escalate_after": 300})
    now = time.time()
    snap = p.sm.snapshot
    snap.state = WatchState.OFFLINE.value
    snap.offline_since = now - 400
    assert p._next_escalation(now) is not None
    assert p._next_escalation(now, muted=True) is None
    snap.acked = True
    assert p._next_escalation(now) is None
    snap.acked = False
    snap.escalated = True
    assert p._next_escalation(now) is None
    snap.escalated = False
    snap.offline_since = now - 100
    assert p._next_escalation(now) is None
    p2 = make_plugin(tmp_path, monkeypatch, {"escalate_after": 0})
    p2.sm.snapshot.state = WatchState.OFFLINE.value
    p2.sm.snapshot.offline_since = now - 9999
    assert p2._next_escalation(now) is None


def test_ack_suppresses_repeat_and_escalate(tmp_path, monkeypatch) -> None:
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {"repeat_alert_interval": 60, "escalate_after": 60},
    )
    now = time.time()
    snap = p.sm.snapshot
    snap.state = WatchState.OFFLINE.value
    snap.last_alert_ts = now - 999
    snap.offline_since = now - 999
    assert p._repeat_alert_due(now) is True
    assert p._next_escalation(now) is not None
    snap.acked = True
    assert p._repeat_alert_due(now) is False
    assert p._next_escalation(now) is None


def test_ack_command_and_recover_reset(tmp_path, monkeypatch) -> None:
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {
            "offline_threshold": 1,
            "online_threshold": 1,
            "alert_cooldown": 0,
            "repeat_alert_interval": 0,
        },
    )
    p.probe = FakeProbe(ok=False, reason="down")

    async def fake_emit(ev: str, **kwargs) -> None:  # noqa: ARG001
        return None

    monkeypatch.setattr(p, "_emit_alert", fake_emit)
    asyncio.run(p._run_probe_cycle())
    assert p.sm.state == WatchState.OFFLINE
    text = "\n".join(collect(p, "cmd_ack"))
    assert "已确认离线告警" in text
    assert p.sm.snapshot.acked is True
    # 恢复后自动清除确认/升级标记
    p.probe = FakeProbe(ok=True)
    asyncio.run(p._run_probe_cycle())
    assert p.sm.state == WatchState.ONLINE
    assert p.sm.snapshot.acked is False
    assert p.sm.snapshot.escalated is False
    assert "没有处于离线状态" in "\n".join(collect(p, "cmd_ack"))


def test_cycle_emits_escalate_once(tmp_path, monkeypatch) -> None:
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {
            "offline_threshold": 1,
            "online_threshold": 1,
            "alert_cooldown": 0,
            "repeat_alert_interval": 0,
            "escalate_after": 60,
            "escalate_channels": ["webhook"],
        },
    )
    p.probe = FakeProbe(ok=False, reason="down")
    emitted: list[tuple[str, dict]] = []

    async def fake_emit(ev: str, **kwargs) -> None:
        emitted.append((ev, kwargs))

    monkeypatch.setattr(p, "_emit_alert", fake_emit)
    asyncio.run(p._run_probe_cycle())
    assert emitted and emitted[0][0] == "offline"

    p.sm.snapshot.offline_since = time.time() - 120
    asyncio.run(p._run_probe_cycle())
    assert [e for e, _ in emitted] == ["offline", "escalate"]
    assert emitted[-1][1].get("channels") == ["webhook"]
    assert p.sm.snapshot.escalated is True

    asyncio.run(p._run_probe_cycle())  # 已升级过，不重复
    assert [e for e, _ in emitted] == ["offline", "escalate"]


# ----------------------------------------------------------------------
# 三、多目标告警聚合
# ----------------------------------------------------------------------


def test_multi_target_offline_aggregated(tmp_path, monkeypatch) -> None:
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {
            "watch_targets": ["A", "B"],
            "offline_threshold": 1,
            "online_threshold": 1,
            "alert_cooldown": 0,
            "repeat_alert_interval": 0,
            "aggregate_alerts": True,
        },
    )
    p.probe = FakeProbe(ok=False, reason="down")
    p._extra_probes["B"] = FakeProbe(ok=False, reason="down")
    single_emits: list = []
    agg_emits: list = []

    async def fake_emit(ev: str, **kwargs) -> None:
        single_emits.append((ev, kwargs))

    async def fake_agg(ev: str, items) -> None:
        agg_emits.append((ev, [t for _e, t, _s in items]))

    monkeypatch.setattr(p, "_emit_alert", fake_emit)
    monkeypatch.setattr(p, "_emit_aggregate_alert", fake_agg)
    asyncio.run(p._run_probe_cycle())
    assert single_emits == []
    assert agg_emits == [("offline", ["A", "B"])]


def test_aggregation_can_be_disabled(tmp_path, monkeypatch) -> None:
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {
            "watch_targets": ["A", "B"],
            "offline_threshold": 1,
            "alert_cooldown": 0,
            "repeat_alert_interval": 0,
            "aggregate_alerts": False,
        },
    )
    p.probe = FakeProbe(ok=False, reason="down")
    p._extra_probes["B"] = FakeProbe(ok=False, reason="down")
    singles: list = []
    aggs: list = []

    async def fake_emit(ev: str, **kwargs) -> None:
        singles.append((ev, kwargs.get("target")))

    async def fake_agg(ev: str, items) -> None:  # noqa: ARG001
        aggs.append(ev)

    monkeypatch.setattr(p, "_emit_alert", fake_emit)
    monkeypatch.setattr(p, "_emit_aggregate_alert", fake_agg)
    asyncio.run(p._run_probe_cycle())
    assert aggs == []
    assert singles == [("offline", "A"), ("offline", "B")]


def test_aggregate_render_contains_targets(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch, {"watch_targets": ["A", "B"]})
    p.sm.snapshot.fail_streak = 3
    p.sm.snapshot.last_error = "timeout"
    p._extra_sms["B"].snapshot.fail_streak = 4
    p._extra_sms["B"].snapshot.last_error = "http 502"
    title, body = asyncio.run(
        p._render_aggregate_alert(
            "offline",
            [
                ("offline", "A", p.sm),
                ("offline", "B", p._extra_sms["B"]),
            ],
        )
    )
    assert "2 个目标离线" in title
    assert "A" in body and "B" in body
    assert "timeout" in body and "http 502" in body


# ----------------------------------------------------------------------
# 四、可用率报告 / 诊断包
# ----------------------------------------------------------------------


def _seed_day(p: QQWatchdogPlugin, target: str, **overrides) -> str:
    today = _day_key(time.time())
    bucket = {"days": {today: dict(overrides)}}
    stats = p.store.get_stats()
    buckets = stats.get("targets")
    if not isinstance(buckets, dict):
        buckets = {}
    buckets[target] = bucket
    stats["targets"] = buckets
    p.store.set_stats(stats)
    return today


def test_wd_report_outputs_uptime_and_worst_day(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    today = _seed_day(
        p,
        p._primary_target,
        offline_count=2,
        offline_seconds=3600.0,
        max_offline_seconds=3600.0,
        recover_count=2,
        recover_sum_seconds=3600.0,
    )
    text = "\n".join(collect(p, "cmd_report", FakeEvent(), 7))
    assert "可用率报告（近 7 天）" in text
    assert "掉线：2 次" in text
    assert "最差一天：" in text and today in text
    assert "平均恢复" in text and "平均无故障" in text
    assert "100.00%" not in text  # 7 天内有离线，非 100%
    # 非法天数
    bad = "\n".join(collect(p, "cmd_report", FakeEvent(), "abc"))
    assert "天数参数无效" in bad


def test_wd_diag_hides_secrets_and_shows_state(tmp_path, monkeypatch) -> None:
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {
            "email_enable": True,
            "email_smtp_host": "smtp.qq.com",
            "email_username": "bot@example.com",
            "email_password": "super-secret-authcode",
            "email_recipients": "ops@example.com",
        },
    )
    p._breaker.record_failure("email")
    text = "\n".join(collect(p, "cmd_diag"))
    assert "诊断包" in text
    assert "目标 aiocqhttp" in text or "目标 aiocqhttp：" in text or "aiocqhttp" in text
    assert "未送达队列" in text
    assert "熔断：" in text
    assert "super-secret-authcode" not in text
    assert "bot@example.com" not in text  # 诊断包不打印账号/收件人


# ----------------------------------------------------------------------
# 五、探活附加检查（登录态 / 群活跃度）
# ----------------------------------------------------------------------


def _login_probe(monkeypatch, response: dict) -> PlatformProbe:
    ctx = FakeContext([FakeClientInst()])
    ctx.get_platform_inst = lambda pid: FakeClientInst()  # type: ignore[method-assign]
    probe = PlatformProbe(
        context=ctx,
        platform_id="绘梨衣",
        http_status_url="http://onebot.test/get_status",
        timeout=1.0,
        check_login_info=True,
    )

    async def fake_fetch(url: str) -> dict:
        assert url == "http://onebot.test/get_login_info"
        return response

    monkeypatch.setattr(probe, "_fetch_json", fake_fetch)
    return probe


def test_probe_login_info_ok_and_fail(monkeypatch) -> None:
    ok_probe = _login_probe(
        monkeypatch, {"status": "ok", "retcode": 0, "data": {"user_id": 1}}
    )
    res = asyncio.run(ok_probe.probe())
    assert res.ok is True

    bad = _login_probe(monkeypatch, {"status": "ok", "retcode": 0, "data": {}})
    res2 = asyncio.run(bad.probe())
    assert res2.ok is False and res2.method == "login"
    assert "no logged-in user_id" in res2.reason


def test_probe_group_activity_baseline_and_idle(monkeypatch) -> None:
    ctx = FakeContext([FakeClientInst()])
    ctx.get_platform_inst = lambda pid: FakeClientInst()  # type: ignore[method-assign]
    shared: dict[str, float] = {}
    probe = PlatformProbe(
        context=ctx,
        platform_id="绘梨衣",
        timeout=1.0,
        watch_groups=["10001"],
        group_idle_timeout=60.0,
        group_last_msg=shared,
    )
    # 首次观察：建立基线，不误报
    res1 = asyncio.run(probe.probe())
    assert res1.ok is True and "10001" in shared
    # 长时间无消息：判失败
    shared["10001"] = time.time() - 120
    res2 = asyncio.run(probe.probe())
    assert res2.ok is False and res2.method == "group"
    assert "group 10001" in res2.reason
    # 有新消息：恢复成功
    shared["10001"] = time.time()
    res3 = asyncio.run(probe.probe())
    assert res3.ok is True


def test_plugin_on_any_message_records_group_time(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    p.probe = FakeProbe(ok=True)
    p._group_last_msg.clear()
    asyncio.run(p.on_any_message(ButtonEvent(gid="10001")))
    assert "10001" in p._group_last_msg


# ----------------------------------------------------------------------
# 六、告警按钮交互 + 视图数据接口
# ----------------------------------------------------------------------


def test_button_handlers_ack_mute_probe(tmp_path, monkeypatch) -> None:
    ctx = FakeContext()
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {"watch_targets": ["A", "B"], "offline_threshold": 1, "alert_cooldown": 0},
        ctx,
    )
    p.sm.snapshot.state = WatchState.OFFLINE.value
    p._extra_sms["B"].snapshot.state = WatchState.OFFLINE.value

    ev = ButtonEvent(data={"target": "A"})
    text = "\n".join(collect(p, "on_btn_ack", ev))
    assert "已确认：A" in text
    assert p.sm.snapshot.acked is True
    assert p._extra_sms["B"].snapshot.acked is False

    p.probe = FakeProbe(ok=True)
    text2 = "\n".join(collect(p, "on_btn_probe", ButtonEvent(data={"target": "A"})))
    assert "在线" in text2

    text3 = "\n".join(collect(p, "on_btn_mute60", ButtonEvent()))
    assert "已静默" in text3
    assert p.sm.is_muted() and p._extra_sms["B"].is_muted()

    # 注册了视图后端接口与 Prometheus 指标端点
    p._register_web_api()
    routes = {r[0]: r for r in ctx.registered_web_apis}
    route, _handler, methods, _desc = routes["/astrbot_plugin_qq_watchdog/dashboard"]
    assert route == "/astrbot_plugin_qq_watchdog/dashboard"
    assert methods == ["GET", "POST"]
    assert "/astrbot_plugin_qq_watchdog/metrics" in routes


def test_platform_notifier_builds_action_row(tmp_path, monkeypatch) -> None:
    class SendCtx:
        def __init__(self) -> None:
            self.calls: list = []

        async def send_message(self, umo, chain):
            self.calls.append((umo, chain))
            return True

    ctx = SendCtx()
    notifier = PlatformNotifier(ctx, "qq_official", "umo1")
    notifier.set_alert_button_row(
        {
            "buttons": [
                {
                    "id": "watchdog:ack",
                    "label": "确认",
                    "data": {"target": "A"},
                    "style": "primary",
                }
            ],
            "fallback_text": "fallback",
        }
    )
    assert asyncio.run(notifier.send("标题", "正文")) is True
    chain = ctx.calls[0][1]
    types = [type(c).__name__ for c in chain.chain]
    assert "ActionRow" in types
    # 非支持平台（如 webchat）退回纯文本，不带按钮
    ctx2 = SendCtx()
    n2 = PlatformNotifier(ctx2, "webchat", "umo2")
    n2.set_alert_button_row({"buttons": [{"id": "x", "label": "y"}]})
    assert asyncio.run(n2.send("T", "B")) is True
    assert all(type(c).__name__ != "ActionRow" for c in ctx2.calls[0][1].chain)


def test_dashboard_payload_shape(tmp_path, monkeypatch) -> None:
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {"watch_targets": ["A", "B"], "offline_threshold": 1, "alert_cooldown": 0},
    )
    p.probe = FakeProbe(ok=False, reason="down")
    p._extra_probes["B"] = FakeProbe(ok=True)

    async def fake_emit(ev: str, **kwargs) -> None:  # noqa: ARG001
        return None

    monkeypatch.setattr(p, "_emit_alert", fake_emit)
    asyncio.run(p._run_probe_cycle())
    payload = p._dashboard_payload()
    assert payload["enabled"] is True
    assert {t["target"] for t in payload["targets"]} == {"A", "B"}
    state_a = next(t for t in payload["targets"] if t["target"] == "A")
    assert state_a["state"] == "OFFLINE"
    assert state_a["today_offline"] == 1
    assert payload["events"]
    assert payload["events"][0]["target"] == "A"
    assert payload["undelivered"] == 0
    assert "breaker" in payload and "channels" in payload


# ----------------------------------------------------------------------
# 七、个人推送预设
# ----------------------------------------------------------------------


def test_webhook_bark_pushplus_serverchan_payloads() -> None:
    bark = WebhookNotifier(
        "https://api.day.app/push", secret="devkey", webhook_type="bark"
    )
    _, body, _ = bark.build_request("T", "B", now=1)
    assert body == {"title": "T", "body": "B", "device_key": "devkey"}

    pplus = WebhookNotifier(
        "https://www.pushplus.plus/send", secret="tok", webhook_type="pushplus"
    )
    _, body, _ = pplus.build_request("T", "B", now=1)
    assert body == {
        "title": "T",
        "content": "B",
        "template": "txt",
        "token": "tok",
    }

    schan = WebhookNotifier(
        "https://sctapi.ftqq.com/SENDKEY.send", webhook_type="serverchan"
    )
    _, body, headers = schan.build_request("T", "B", now=1)
    assert body == {"title": "T", "desp": "B"}
    assert "x-www-form-urlencoded" in headers["Content-Type"]


def test_format_duration_unused_guard() -> None:
    # 确保 format_duration 被导入使用（报告/统计共用）
    assert format_duration(3600) == "1 小时 0 分钟"
