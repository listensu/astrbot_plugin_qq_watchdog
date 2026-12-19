"""第二梯队扩展的回归测试：渠道熔断、Webhook 预设、/wd_list、多目标监控。"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import sys
import time
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from astrbot.api.star import StarTools  # noqa: E402
from astrbot_plugin_qq_watchdog.dispatcher import ChannelBreaker, dispatch  # noqa: E402
from astrbot_plugin_qq_watchdog.main import (  # noqa: E402
    QQWatchdogPlugin,
    _day_key,
)
from astrbot_plugin_qq_watchdog.notifiers.base import BaseNotifier  # noqa: E402
from astrbot_plugin_qq_watchdog.notifiers.webhook import WebhookNotifier  # noqa: E402
from astrbot_plugin_qq_watchdog.probe import ProbeResult  # noqa: E402
from astrbot_plugin_qq_watchdog.state_machine import (  # noqa: E402
    Transition,
    WatchState,
)


class FakeMeta:
    def __init__(self, pid: str, name: str) -> None:
        self.id = pid
        self.name = name


class FakeInst:
    def __init__(self, pid: str, name: str) -> None:
        self._meta = FakeMeta(pid, name)

    def meta(self) -> FakeMeta:
        return self._meta


class FakePM:
    def __init__(self, insts: list[FakeInst]) -> None:
        self.platform_insts = insts


class FakeContext:
    def __init__(self, insts: list[FakeInst] | None = None) -> None:
        self.platform_manager = FakePM(insts or [])

    async def get_locale(self, umo=None) -> str:  # noqa: ARG002
        return "zh-CN"

    def get_platform_inst(self, platform_id):  # noqa: ARG002
        for inst in self.platform_manager.platform_insts:
            if inst.meta().id == platform_id:
                return inst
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


class FakeNotifier(BaseNotifier):
    def __init__(self, name: str, results: list[bool]) -> None:
        super().__init__(name=name)
        self.results = list(results)
        self.calls = 0

    async def send(self, title: str, text: str) -> bool:  # noqa: ARG002
        idx = min(self.calls, len(self.results) - 1)
        self.calls += 1
        return self.results[idx]


class FakeProbe:
    def __init__(self, ok: bool = True, reason: str = "") -> None:
        self.platform_id = ""
        self.ok = ok
        self.reason = reason

    async def probe(self) -> ProbeResult:
        return ProbeResult(ok=self.ok, method="instance", reason=self.reason)


def make_plugin(
    tmp_path,
    monkeypatch,
    cfg: dict | None = None,
    insts: list[FakeInst] | None = None,
) -> QQWatchdogPlugin:
    monkeypatch.setattr(
        StarTools, "get_data_dir", classmethod(lambda cls, n=None: tmp_path)
    )
    return QQWatchdogPlugin(FakeContext(insts), config=FakeConfig(cfg or {}))


def run_cmd(plugin: QQWatchdogPlugin, cmd: str, *args, **kwargs) -> list[str]:
    async def collect() -> list[str]:
        return [msg async for msg in getattr(plugin, cmd)(FakeEvent(), *args, **kwargs)]

    return asyncio.run(collect())


# ----------------------------------------------------------------------
# 一、渠道熔断
# ----------------------------------------------------------------------


def test_breaker_trips_skips_and_recovers_after_cooldown() -> None:
    clock = [1000.0]
    breaker = ChannelBreaker(threshold=2, cooldown=300, now_fn=lambda: clock[0])
    chan = FakeNotifier("a", [False, False, True])

    r1 = asyncio.run(dispatch([chan], "t", "b", retries=0, breaker=breaker))
    assert r1.failed == ["a"] and not breaker.should_skip("a")
    r2 = asyncio.run(dispatch([chan], "t", "b", retries=0, breaker=breaker))
    assert r2.failed == ["a"] and breaker.should_skip("a")

    # 熔断中：直接跳过，不再调用渠道。
    r3 = asyncio.run(dispatch([chan], "t", "b", retries=0, breaker=breaker))
    assert r3.skipped == ["a"] and r3.failed == [] and r3.delivered == []
    assert chan.calls == 2

    # 冷却到期后放行一次试探，成功则恢复。
    clock[0] += 301.0
    assert not breaker.should_skip("a")
    r4 = asyncio.run(dispatch([chan], "t", "b", retries=0, breaker=breaker))
    assert r4.delivered == ["a"] and chan.calls == 3
    assert not breaker.should_skip("a")


def test_breaker_success_resets_failure_streak() -> None:
    breaker = ChannelBreaker(threshold=2, cooldown=60, now_fn=lambda: 1.0)
    ok = FakeNotifier("a", [True])
    fail = FakeNotifier("a", [False])
    asyncio.run(dispatch([fail], "t", "b", retries=0, breaker=breaker))
    asyncio.run(dispatch([ok], "t", "b", retries=0, breaker=breaker))
    asyncio.run(dispatch([fail], "t", "b", retries=0, breaker=breaker))
    # 连续计数已被成功清零，再失败一次不足 2 次，不熔断。
    assert not breaker.should_skip("a")


def test_breaker_disabled_when_threshold_zero() -> None:
    breaker = ChannelBreaker(threshold=0, cooldown=300, now_fn=lambda: 1.0)
    fail = FakeNotifier("a", [False])
    asyncio.run(dispatch([fail], "t", "b", retries=0, breaker=breaker))
    assert not breaker.should_skip("a")
    assert breaker.snapshot() == {}


def test_breaker_parallel_skips_only_tripped_channel() -> None:
    clock = [10.0]
    breaker = ChannelBreaker(threshold=1, cooldown=100, now_fn=lambda: clock[0])
    bad = FakeNotifier("bad", [False])
    good = FakeNotifier("good", [True])
    asyncio.run(
        dispatch([bad, good], "t", "b", mode="parallel", retries=0, breaker=breaker)
    )
    assert breaker.should_skip("bad")

    res = asyncio.run(
        dispatch([bad, good], "t", "b", mode="parallel", retries=0, breaker=breaker)
    )
    assert res.skipped == ["bad"]
    assert res.delivered == ["good"]
    assert bad.calls == 1


def test_plugin_emit_alert_passes_breaker(tmp_path, monkeypatch) -> None:
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {
            "channel_breaker_threshold": 1,
            "channel_breaker_cooldown": 3600,
            "channel_retries": 0,
        },
    )
    fake = FakeNotifier("fake", [False])
    monkeypatch.setattr(QQWatchdogPlugin, "_build_notifiers", lambda self: [fake])
    asyncio.run(p._emit_alert("offline"))
    assert p._breaker.should_skip("fake")
    # 第二次告警被熔断跳过，不再调用渠道。
    asyncio.run(p._emit_alert("recover"))
    assert fake.calls == 1
    assert len(p.store.pending_undelivered()) == 2


# ----------------------------------------------------------------------
# 二、Webhook 预设
# ----------------------------------------------------------------------


def test_webhook_generic_payload_and_bearer() -> None:
    w = WebhookNotifier("https://example.test/hook", secret="tok")
    url, body, headers = w.build_request("T", "B", now=1700000000)
    assert url == "https://example.test/hook"
    assert body == {"title": "T", "text": "B"}
    assert headers.get("Authorization") == "Bearer tok"


def test_webhook_wecom_payload() -> None:
    w = WebhookNotifier("https://qyapi.test/hook", webhook_type="wecom")
    _, body, headers = w.build_request("告警", "正文", now=1700000000)
    assert body == {"msgtype": "text", "text": {"content": "告警\n正文"}}
    assert "Authorization" not in headers


def test_webhook_dingtalk_signature_in_url() -> None:
    secret = "SECdt"
    ts = 1700000000
    w = WebhookNotifier(
        "https://oapi.test/robot/send?access_token=abc",
        secret=secret,
        webhook_type="dingtalk",
    )
    url, body, _ = w.build_request("T", "B", now=ts)
    string_to_sign = f"{ts}\n{secret}"
    expected = base64.b64encode(
        hmac.new(
            secret.encode("utf-8"),
            string_to_sign.encode("utf-8"),
            hashlib.sha256,
        ).digest()
    ).decode("utf-8")
    assert url.startswith("https://oapi.test/robot/send?access_token=abc&")
    assert f"timestamp={ts}" in url
    assert "sign=" + urllib.parse.quote_plus(expected) in url
    assert body == {"msgtype": "text", "text": {"content": "T\nB"}}


def test_webhook_feishu_signature_in_body() -> None:
    secret = "SECfs"
    ts = 1700000000
    w = WebhookNotifier(
        "https://open.feishu.test/hook", secret=secret, webhook_type="feishu"
    )
    _, body, _ = w.build_request("T", "B", now=ts)
    string_to_sign = f"{ts}\n{secret}"
    expected = base64.b64encode(
        hmac.new(string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
    ).decode("utf-8")
    assert body["msg_type"] == "text"
    assert body["content"] == {"text": "T\nB"}
    assert body["timestamp"] == str(ts)
    assert body["sign"] == expected


def test_webhook_unknown_type_falls_back_to_generic() -> None:
    w = WebhookNotifier("https://x.test/h", webhook_type="nope")
    assert w.webhook_type == "generic"


def test_build_notifiers_passes_webhook_type(tmp_path, monkeypatch) -> None:
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {
            "webhook_enable": True,
            "webhook_url": "https://oapi.test/robot",
            "webhook_secret": "sec",
            "webhook_type": "dingtalk",
            "channel_order": ["webhook"],
        },
    )
    notifiers = p._build_notifiers()
    assert len(notifiers) == 1
    assert isinstance(notifiers[0], WebhookNotifier)
    assert notifiers[0].webhook_type == "dingtalk"


# ----------------------------------------------------------------------
# 三、/wd_list
# ----------------------------------------------------------------------


def test_wd_list_shows_instances_and_current(tmp_path, monkeypatch) -> None:
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {"watch_target": "aiocqhttp"},
        [FakeInst("绘梨衣", "aiocqhttp"), FakeInst("webchat", "webchat")],
    )
    text = "\n".join(run_cmd(p, "cmd_list"))
    assert "可用平台实例" in text
    assert "绘梨衣" in text and "aiocqhttp" in text
    assert "webchat" in text
    assert "← 当前监控" in text
    # 当前监控是解析后的实例 ID「绘梨衣」那一行。
    current_line = next(line for line in text.splitlines() if "← 当前监控" in line)
    assert "绘梨衣" in current_line


def test_wd_list_empty(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    assert "没有已加载的平台实例" in "\n".join(run_cmd(p, "cmd_list"))


# ----------------------------------------------------------------------
# 四、多目标监控
# ----------------------------------------------------------------------


def test_configured_targets_dedupe_and_single_fallback(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch, {"watch_targets": ["甲", "乙", "甲", " "]})
    assert p._targets == ["甲", "乙"]
    assert p._primary_target == "甲"
    assert set(p._extra_sms) == {"乙"}

    p2 = make_plugin(tmp_path, monkeypatch, {"watch_target": "aiocqhttp"})
    assert p2._targets == ["aiocqhttp"]
    assert p2._extra_sms == {}


def test_multi_target_cycle_independent_state_and_alert(tmp_path, monkeypatch) -> None:
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {
            "watch_targets": ["绘梨衣", "aiocqhttp"],
            "offline_threshold": 1,
            "online_threshold": 1,
            "alert_cooldown": 0,
            "repeat_alert_interval": 0,
        },
    )
    p.probe = FakeProbe(ok=True)
    p._extra_probes["aiocqhttp"] = FakeProbe(ok=False, reason="down")
    emitted: list[tuple[str, str | None]] = []

    async def fake_emit(ev: str, *, target=None, sm=None) -> None:  # noqa: ARG001
        emitted.append((ev, target))

    monkeypatch.setattr(p, "_emit_alert", fake_emit)
    asyncio.run(p._run_probe_cycle())

    assert p.sm.state == WatchState.ONLINE
    assert p._extra_sms["aiocqhttp"].state == WatchState.OFFLINE
    assert ("offline", "aiocqhttp") in emitted

    # 两个目标的快照都落盘；旧版顶层 state 同步主目标。
    states = p.store.get_states()
    assert set(states) == {"绘梨衣", "aiocqhttp"}
    assert p.store.get_state()["state"] == WatchState.ONLINE.value
    # 事件记录带 target。
    probe_events = [e for e in p.store.load()["events"] if e.get("kind") == "probe"]
    assert probe_events[-1]["target"] == "aiocqhttp"
    assert probe_events[-1]["state"] == "OFFLINE"

    status = "\n".join(run_cmd(p, "cmd_status"))
    assert "目标状态：绘梨衣=ONLINE, aiocqhttp=OFFLINE" in status
    stats = "\n".join(run_cmd(p, "cmd_stats"))
    assert "【aiocqhttp】" in stats
    assert "今日：掉线 1 次" in stats


def test_multi_target_probe_command_with_target(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch, {"watch_targets": ["绘梨衣", "aiocqhttp"]})
    p._extra_probes["aiocqhttp"] = FakeProbe(ok=False, reason="down")
    text = "\n".join(run_cmd(p, "cmd_probe", "aiocqhttp"))
    assert "aiocqhttp" in text and "离线" in text and "down" in text

    unknown = "\n".join(run_cmd(p, "cmd_probe", "不存在"))
    assert "未知目标：不存在" in unknown
    assert "绘梨衣, aiocqhttp" in unknown


def test_target_state_restored_from_store(tmp_path, monkeypatch) -> None:
    p = make_plugin(
        tmp_path, monkeypatch, {"watch_targets": ["甲", "乙"], "offline_threshold": 1}
    )
    p.probe = FakeProbe(ok=False, reason="down")
    p._extra_probes["乙"] = FakeProbe(ok=True)
    emitted: list = []

    async def fake_emit(ev: str, *, target=None, sm=None) -> None:  # noqa: ARG001
        emitted.append((ev, target))

    monkeypatch.setattr(p, "_emit_alert", fake_emit)
    asyncio.run(p._run_probe_cycle())
    assert p.sm.state == WatchState.OFFLINE
    assert p._extra_sms["乙"].state == WatchState.ONLINE

    # 重建插件：主目标 OFFLINE 从 states 恢复，另一目标保持 ONLINE。
    p2 = make_plugin(
        tmp_path, monkeypatch, {"watch_targets": ["甲", "乙"], "offline_threshold": 1}
    )
    assert p2.sm.state == WatchState.OFFLINE
    assert p2._extra_sms["乙"].state == WatchState.ONLINE


def test_legacy_stats_migrate_into_primary_bucket(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    today = _day_key(time.time())
    p.store.set_stats(
        {
            "days": {
                today: {
                    "offline_count": 2,
                    "offline_seconds": 0.0,
                    "max_offline_seconds": 0.0,
                    "recover_count": 0,
                    "recover_sum_seconds": 0.0,
                }
            },
            "last_offline_ts": 123.0,
        }
    )
    p._record_transition_stats(
        Transition(WatchState.OFFLINE, WatchState.SUSPECT, True, True, "offline", False)
    )
    stats = p.store.get_stats()
    assert "days" not in stats  # 顶层旧结构已迁走
    bucket = stats["targets"][p._primary_target]
    assert bucket["last_offline_ts"] > 0.0  # 本次离线时间（旧值被新事件刷新）
    assert bucket["days"][today]["offline_count"] == 3  # 旧计数 2 + 本次 1
