"""第一梯队增强的回归测试：未送达补发、掉线统计/历史、持续离线提醒。

覆盖：
* 未送达告警队列的自动重试（指数退避 / 0=关闭）、24 小时过期丢弃、恢复/手动补发；
* `/wd_resend`、`/wd_status` 未送达条数、`/wd_stats` 今日/近 7 天汇总、`/wd_history` 切换事件；
* `repeat_alert_interval`：只发一次/按间隔提醒/静默不发/0=关闭，提醒正文带持续时间。
"""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from astrbot.api.star import StarTools  # noqa: E402
from astrbot_plugin_qq_watchdog.i18n import format_duration, t  # noqa: E402
from astrbot_plugin_qq_watchdog.main import (  # noqa: E402
    _UNDELIVERED_TTL,
    QQWatchdogPlugin,
    _day_key,
)
from astrbot_plugin_qq_watchdog.probe import ProbeResult  # noqa: E402
from astrbot_plugin_qq_watchdog.state_machine import (  # noqa: E402
    Transition,
    WatchState,
)


class FakeContext:
    async def get_locale(self, umo=None) -> str:  # noqa: ARG002
        return "zh-CN"

    def get_platform_inst(self, platform_id):  # noqa: ARG002
        return None


class FakeConfig(dict):
    def save_config(self) -> None:
        self["_saved"] = True


class FakeEvent:
    unified_msg_origin = "webchat:FriendMessage:tester"
    message_str = ""

    def is_admin(self) -> bool:
        return True

    def plain_result(self, text: str) -> str:
        return text


class FakeNotifier:
    def __init__(self, name: str = "fake", ok: bool = True) -> None:
        self.name = name
        self.ok = ok
        self.calls: list[tuple[str, str]] = []

    async def send(self, title: str, text: str) -> bool:
        self.calls.append((title, text))
        return self.ok


class FakeProbe:
    def __init__(self, ok: bool = False, reason: str = "timeout") -> None:
        self.platform_id = "aiocqhttp"
        self.ok = ok
        self.reason = reason

    async def probe(self) -> ProbeResult:
        return ProbeResult(ok=self.ok, method="instance", reason=self.reason)


def make_plugin(tmp_path, monkeypatch, cfg: dict | None = None) -> QQWatchdogPlugin:
    monkeypatch.setattr(
        StarTools, "get_data_dir", classmethod(lambda cls, n=None: tmp_path)
    )
    return QQWatchdogPlugin(FakeContext(), config=FakeConfig(cfg or {}))


def run_cmd(plugin: QQWatchdogPlugin, cmd: str, *args, **kwargs) -> list[str]:
    async def collect() -> list[str]:
        return [msg async for msg in getattr(plugin, cmd)(FakeEvent(), *args, **kwargs)]

    return asyncio.run(collect())


def pending_item(ts: float | None = None, **extra) -> dict:
    item = {
        "event": "offline",
        "title": "QQ 看门狗：aiocqhttp 掉线",
        "text": "离线",
        "ts": time.time() if ts is None else ts,
        "attempts": 0,
        "last_try_ts": 0.0,
    }
    item.update(extra)
    return item


# ----------------------------------------------------------------------
# 一、未送达告警补发
# ----------------------------------------------------------------------


def test_flush_undelivered_delivers_and_clears(tmp_path, monkeypatch) -> None:
    """补发成功：队列清空，渠道收到原始标题/正文。"""
    p = make_plugin(tmp_path, monkeypatch)
    p.store.add_undelivered(pending_item())
    fake = FakeNotifier(ok=True)
    monkeypatch.setattr(QQWatchdogPlugin, "_build_notifiers", lambda self: [fake])

    res = asyncio.run(p._flush_undelivered(force=True))
    assert res == {"delivered": 1, "failed": 0, "expired": 0, "pending": 0}
    assert p.store.pending_undelivered() == []
    assert len(fake.calls) == 1 and fake.calls[0][0].startswith("QQ 看门狗")


def test_flush_undelivered_waits_for_backoff_then_records_failure(
    tmp_path, monkeypatch
) -> None:
    """未到重试间隔不发送；到期失败后 attempts+1 并按 2 倍退避。"""
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {"undelivered_retry_interval": 300, "channel_retries": 0},
    )
    now = time.time()
    p.store.add_undelivered(pending_item(ts=now))
    fake = FakeNotifier(ok=False)
    monkeypatch.setattr(QQWatchdogPlugin, "_build_notifiers", lambda self: [fake])

    # 刚入队（未到 300s）不尝试。
    res0 = asyncio.run(p._flush_undelivered())
    assert res0["pending"] == 1 and res0["failed"] == 0
    assert fake.calls == []

    # 把入队时间前移到 400s 前，到期后尝试失败。
    p.store.set_undelivered([pending_item(ts=now - 400)])
    res1 = asyncio.run(p._flush_undelivered())
    assert res1["failed"] == 1 and res1["delivered"] == 0 and res1["pending"] == 1
    item = p.store.pending_undelivered()[0]
    assert item["attempts"] == 1
    assert item["last_try_ts"] > 0
    assert len(fake.calls) == 1

    # 失败一次后间隔翻倍（600s），立即重试不再发送。
    res2 = asyncio.run(p._flush_undelivered())
    assert res2["failed"] == 0 and res2["pending"] == 1
    assert len(fake.calls) == 1


def test_flush_undelivered_zero_interval_disables_auto_only(
    tmp_path, monkeypatch
) -> None:
    """间隔 0：自动周期不补发，但 force（/wd_resend / 恢复后）仍可补发。"""
    p = make_plugin(tmp_path, monkeypatch, {"undelivered_retry_interval": 0})
    p.store.add_undelivered(pending_item(ts=time.time() - 1000))
    fake = FakeNotifier(ok=True)
    monkeypatch.setattr(QQWatchdogPlugin, "_build_notifiers", lambda self: [fake])

    res = asyncio.run(p._flush_undelivered())
    assert res["pending"] == 1 and res["delivered"] == 0
    assert fake.calls == []

    res2 = asyncio.run(p._flush_undelivered(force=True))
    assert res2["delivered"] == 1
    assert p.store.pending_undelivered() == []


def test_flush_undelivered_drops_expired(tmp_path, monkeypatch) -> None:
    """超过 24 小时的未送达告警直接丢弃，不再发送。"""
    p = make_plugin(tmp_path, monkeypatch)
    old = time.time() - _UNDELIVERED_TTL - 10
    p.store.add_undelivered(pending_item(ts=old))
    fake = FakeNotifier(ok=True)
    monkeypatch.setattr(QQWatchdogPlugin, "_build_notifiers", lambda self: [fake])

    res = asyncio.run(p._flush_undelivered(force=True))
    assert res["expired"] == 1 and res["pending"] == 0
    assert fake.calls == []
    assert p.store.pending_undelivered() == []


def test_emit_alert_all_failed_enqueues_attempt_fields(tmp_path, monkeypatch) -> None:
    """全渠道失败落盘时带上 attempts / last_try_ts，供后续退避重试。"""
    p = make_plugin(tmp_path, monkeypatch, {"channel_retries": 0})
    fake = FakeNotifier(ok=False)
    monkeypatch.setattr(QQWatchdogPlugin, "_build_notifiers", lambda self: [fake])

    asyncio.run(p._emit_alert("offline"))
    items = p.store.pending_undelivered()
    assert len(items) == 1
    assert items[0]["event"] == "offline"
    assert items[0]["attempts"] == 0
    assert items[0]["last_try_ts"] == 0.0


def test_wd_resend_and_status_show_queue(tmp_path, monkeypatch) -> None:
    """/wd_status 显示未送达条数；/wd_resend 手动补发并给出结果回执。"""
    p = make_plugin(tmp_path, monkeypatch)
    p.store.add_undelivered(pending_item())
    fake = FakeNotifier(ok=True)
    monkeypatch.setattr(QQWatchdogPlugin, "_build_notifiers", lambda self: [fake])

    status_text = "\n".join(run_cmd(p, "cmd_status"))
    assert "未送达告警：1 条" in status_text

    text = "\n".join(run_cmd(p, "cmd_resend"))
    assert "成功 1 条" in text
    assert "队列剩余 0 条" in text
    assert p.store.pending_undelivered() == []

    assert "没有待补发" in "\n".join(run_cmd(p, "cmd_resend"))


def test_wd_resend_without_channel_keeps_queue(tmp_path, monkeypatch) -> None:
    """没有可用渠道时手动补发不丢队列。"""
    p = make_plugin(tmp_path, monkeypatch)
    p.store.add_undelivered(pending_item())
    monkeypatch.setattr(QQWatchdogPlugin, "_build_notifiers", lambda self: [])

    text = "\n".join(run_cmd(p, "cmd_resend"))
    assert "没有可用的告警渠道" in text
    assert len(p.store.pending_undelivered()) == 1


# ----------------------------------------------------------------------
# 二、掉线统计与历史
# ----------------------------------------------------------------------


def _transition(
    state: WatchState,
    previous: WatchState,
    *,
    event: str | None,
    changed: bool = True,
) -> Transition:
    return Transition(
        state=state,
        previous=previous,
        changed=changed,
        should_alert=True,
        event=event,
        suppressed=False,
    )


def test_transition_stats_accumulate_and_stats_command(tmp_path, monkeypatch) -> None:
    """掉线计数 + 恢复时长累计；/wd_stats 输出今日/近 7 天汇总。"""
    p = make_plugin(tmp_path, monkeypatch)
    p._record_transition_stats(
        _transition(WatchState.OFFLINE, WatchState.SUSPECT, event="offline")
    )
    today = _day_key(time.time())
    assert p.sm.snapshot.offline_since > 0
    bucket = p.store.get_stats()["targets"][p._primary_target]
    assert bucket["days"][today]["offline_count"] == 1

    p.sm.snapshot.offline_since = time.time() - 120
    dur = p._record_transition_stats(
        _transition(WatchState.ONLINE, WatchState.OFFLINE, event="recover")
    )
    assert 118 <= dur <= 125
    assert p.sm.snapshot.offline_since == 0.0
    day = p.store.get_stats()["targets"][p._primary_target]["days"][today]
    assert day["recover_count"] == 1
    assert day["max_offline_seconds"] >= 118

    text = "\n".join(run_cmd(p, "cmd_stats"))
    assert "掉线统计" in text
    assert "今日：掉线 1 次" in text
    assert "近 7 天：掉线 1 次" in text
    assert "最长单次" in text and "平均恢复" in text


def test_wd_history_lists_transitions_newest_first(tmp_path, monkeypatch) -> None:
    """/wd_history 只列状态切换事件，最新在前；恢复事件带离线时长。"""
    p = make_plugin(tmp_path, monkeypatch)
    now = time.time()
    for ev in (
        {
            "kind": "probe",
            "ok": False,
            "method": "instance",
            "reason": "down",
            "state": "OFFLINE",
            "changed": True,
            "ts": now - 100,
        },
        {
            "kind": "probe",
            "ok": False,
            "method": "instance",
            "reason": "down",
            "state": "OFFLINE",
            "changed": False,
        },
        {
            "kind": "probe",
            "ok": True,
            "method": "instance",
            "reason": "",
            "state": "ONLINE",
            "changed": True,
            "duration": 95.0,
            "ts": now - 5,
        },
    ):
        p.store.append_event(ev)

    lines = "\n".join(run_cmd(p, "cmd_history")).strip().splitlines()
    assert len(lines) == 3  # 标题 + 2 条切换
    assert "恢复在线" in lines[1] and "1 分钟 35 秒" in lines[1]
    assert "掉线" in lines[2]


def test_wd_history_empty(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    assert "暂无掉线/恢复记录" in "\n".join(run_cmd(p, "cmd_history"))


# ----------------------------------------------------------------------
# 三、持续离线提醒
# ----------------------------------------------------------------------


def test_repeat_alert_due_rules(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch, {"repeat_alert_interval": 600})
    now = time.time()
    p.sm.snapshot.state = WatchState.OFFLINE.value
    p.sm.snapshot.last_alert_ts = now - 700
    assert p._repeat_alert_due(now) is True
    p.sm.snapshot.last_alert_ts = now - 100
    assert p._repeat_alert_due(now) is False
    assert p._repeat_alert_due(now, muted=True) is False
    p.sm.snapshot.state = WatchState.ONLINE.value
    assert p._repeat_alert_due(now) is False

    p2 = make_plugin(tmp_path, monkeypatch, {"repeat_alert_interval": 0})
    p2.sm.snapshot.state = WatchState.OFFLINE.value
    p2.sm.snapshot.last_alert_ts = now - 9999
    assert p2._repeat_alert_due(now) is False


def test_repeat_alert_render_contains_duration(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch, {"watch_target": "绘梨衣"})
    title, body = asyncio.run(
        p._render_alert("repeat", failures=5, reason="timeout", duration=3660)
    )
    assert "仍处于离线" in title
    assert "已持续离线：1 小时 1 分钟" in body
    assert "连续失败：5 次" in body


def test_run_probe_cycle_repeat_alert_once_per_interval(tmp_path, monkeypatch) -> None:
    """持续 OFFLINE 时：首次掉线正常告警；之后仅按 repeat_alert_interval 提醒。"""
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {
            "repeat_alert_interval": 300,
            "alert_cooldown": 0,
            "offline_threshold": 1,
        },
    )
    p.probe = FakeProbe(ok=False)
    emits: list[str] = []

    async def fake_emit(ev: str, **kwargs) -> None:
        emits.append(ev)

    monkeypatch.setattr(p, "_emit_alert", fake_emit)

    asyncio.run(p._run_probe_cycle())  # 首次进入 OFFLINE
    asyncio.run(p._run_probe_cycle())  # 持续 OFFLINE，未到提醒间隔
    assert emits == ["offline"]
    # 只记录状态切换事件，不再每轮写 probe 事件。
    assert len(p.store.load()["events"]) == 1

    p.sm.snapshot.last_alert_ts = time.time() - 400
    asyncio.run(p._run_probe_cycle())  # 到达间隔 → 提醒
    assert emits == ["offline", "repeat"]
    asyncio.run(p._run_probe_cycle())  # 刚提醒过，不重复
    assert emits == ["offline", "repeat"]


def test_run_probe_cycle_no_repeat_when_disabled(tmp_path, monkeypatch) -> None:
    """repeat_alert_interval=0 时持续离线不重发（只发首次掉线）。"""
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {"repeat_alert_interval": 0, "alert_cooldown": 0, "offline_threshold": 1},
    )
    p.probe = FakeProbe(ok=False)
    emits: list[str] = []

    async def fake_emit(ev: str, **kwargs) -> None:
        emits.append(ev)

    monkeypatch.setattr(p, "_emit_alert", fake_emit)

    asyncio.run(p._run_probe_cycle())
    asyncio.run(p._run_probe_cycle())
    p.sm.snapshot.last_alert_ts = time.time() - 9999
    asyncio.run(p._run_probe_cycle())
    assert emits == ["offline"]


def test_recover_flushes_undelivered_immediately(tmp_path, monkeypatch) -> None:
    """恢复周期会立即尝试补发未送达队列（不受退避间隔限制）。"""
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {
            "offline_threshold": 1,
            "online_threshold": 1,
            "alert_cooldown": 0,
            "undelivered_retry_interval": 999999,
        },
    )
    # 先让状态机处于 OFFLINE，并塞一条「刚入队」的未送达告警。
    p.sm.on_probe(False, now=time.time())
    p.store.add_undelivered(pending_item(ts=time.time()))
    p.probe = FakeProbe(ok=True)
    fake = FakeNotifier(ok=True)
    monkeypatch.setattr(QQWatchdogPlugin, "_build_notifiers", lambda self: [fake])

    asyncio.run(p._run_probe_cycle())
    assert fake.calls, "恢复时应立即补发"
    assert p.store.pending_undelivered() == []


def test_format_duration() -> None:
    assert format_duration(0) == "0 秒"
    assert format_duration(95) == "1 分钟 35 秒"
    assert format_duration(3660) == "1 小时 1 分钟"
    assert format_duration(95, "en-US") == "1m 35s"


def test_wd_help_lists_new_commands(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    text = "\n".join(run_cmd(p, "cmd_help"))
    for cmd in (
        "/wd_resend",
        "/wd_sys",
        "/wd_history",
        "/wd_stats",
        "/wd_list",
        "/看门狗状态",
        "/看门狗系统",
        "/看门狗统计",
        "/看门狗帮助",
        "/看门狗列表",
    ):
        assert cmd in text
    # 分组分行排版：命令与说明同行，中文别名分组列出。
    lines = text.splitlines()
    assert (
        "【查看】" in lines
        and "【操作】" in lines
        and "【中文别名】把 /wd_ 换成 /看门狗：" in lines
    )
    assert "/wd_status · 运行状态" in lines
    assert "/wd_help · 本帮助" in lines
    for cmd in ("/wd_resend", "/wd_history", "/wd_stats", "/wd_code"):
        assert sum(1 for ln in lines if ln.startswith(cmd)) == 1
    assert sum(ln.count("/看门狗帮助") for ln in lines) == 1
    en = t("cmd_help", "en-US")
    assert "[View]" in en and "[Actions]" in en and "/wd_status · Runtime status" in en
