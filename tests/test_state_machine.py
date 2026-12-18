"""状态机单元测试（纯逻辑，无需 AstrBot 运行时）。

运行：python -m pytest tests/ -q
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from astrbot_plugin_qq_watchdog.state_machine import WatchState, WatchStateMachine  # noqa: E402


def test_single_failure_does_not_alert_ac2():
    """单次失败只进入 SUSPECT，不告警（AC2 防抖）。"""
    sm = WatchStateMachine(offline_threshold=3, online_threshold=2, alert_cooldown=600)
    tr = sm.on_probe(False, reason="timeout", now=1000.0)
    assert tr.state == WatchState.SUSPECT
    assert tr.changed is True
    assert tr.should_alert is False
    assert tr.event is None


def test_three_failures_alert_offline_ac1():
    """连续 3 次失败判定 OFFLINE 并告警（AC1）。"""
    sm = WatchStateMachine(offline_threshold=3, online_threshold=2, alert_cooldown=600)
    sm.on_probe(False, now=1000.0)
    sm.on_probe(False, now=1030.0)
    tr = sm.on_probe(False, now=1060.0)
    assert tr.state == WatchState.OFFLINE
    assert tr.should_alert is True
    assert tr.event == "offline"
    assert sm.snapshot.fail_streak == 3


def test_cooldown_suppresses_repeated_alerts_fr23():
    """冷却期内重复失败不告警，只抑制（FR-2.3）。"""
    sm = WatchStateMachine(offline_threshold=1, online_threshold=1, alert_cooldown=600)
    first = sm.on_probe(False, now=1000.0)
    assert first.should_alert is True
    second = sm.on_probe(False, now=1100.0)  # 100s < 600s
    assert second.should_alert is False
    assert second.suppressed is True
    assert sm.snapshot.suppressed_count == 1
    third = sm.on_probe(False, now=1700.0)  # 700s > 600s
    assert third.should_alert is True


def test_recover_needs_two_successes_ac4():
    """OFFLINE 后需连续 2 次成功才恢复并通知（AC4）。"""
    sm = WatchStateMachine(offline_threshold=1, online_threshold=2, alert_cooldown=0)
    sm.on_probe(False, now=1000.0)  # OFFLINE
    tr1 = sm.on_probe(True, now=1030.0)
    assert tr1.state == WatchState.RECOVERING
    assert tr1.should_alert is False
    tr2 = sm.on_probe(True, now=1060.0)
    assert tr2.state == WatchState.ONLINE
    assert tr2.should_alert is True
    assert tr2.event == "recover"


def test_flapping_stays_online_ac2():
    """失败1次后成功，保持 ONLINE（抖动不误报，AC2）。"""
    sm = WatchStateMachine(offline_threshold=3, online_threshold=2)
    sm.on_probe(False, now=1000.0)  # SUSPECT
    tr = sm.on_probe(True, now=1030.0)
    assert tr.state == WatchState.ONLINE
    assert tr.should_alert is False


def test_mute_suppresses_alert_fr24():
    """静默期内告警被抑制；紧急告警例外可放行（FR-2.4）。"""
    sm = WatchStateMachine(offline_threshold=1, alert_cooldown=0)
    normal = sm.on_probe(False, now=1000.0, muted=True, urgent=False)
    assert normal.should_alert is False
    assert normal.suppressed is True
    sm2 = WatchStateMachine(offline_threshold=1, alert_cooldown=0)
    urgent = sm2.on_probe(False, now=1000.0, muted=True, urgent=True)
    assert urgent.should_alert is True


def test_mute_for_and_is_muted():
    """临时静默 /wd_mute 生效与到期。"""
    sm = WatchStateMachine()
    assert sm.is_muted(now=1000.0) is False
    sm.mute_for(30, now=1000.0)  # 30 分钟 = 1800 秒，静默至 2800
    assert sm.is_muted(now=1010.0) is True
    assert sm.is_muted(now=2799.0) is True
    assert sm.is_muted(now=2801.0) is False
    sm.unmute()
    assert sm.is_muted(now=1010.0) is False


def test_persist_roundtrip_ac8():
    """状态快照序列化后恢复，字段不丢（AC8）。"""
    sm = WatchStateMachine(offline_threshold=3)
    sm.on_probe(False, reason="down", now=1000.0)
    sm.mute_for(10, now=1000.0)
    data = sm.snapshot.to_dict()
    assert data["muted_until"] == 1600.0
    restored = WatchStateMachine()
    restored.load(data)
    assert restored.state == WatchState.SUSPECT
    assert restored.snapshot.muted_until == 1600.0
    assert restored.snapshot.last_error == "down"
