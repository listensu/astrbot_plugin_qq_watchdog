"""被监控端在线状态机（纯逻辑，无 AstrBot 依赖，便于单元测试）。

状态流转（FR-1.3）::

    ONLINE -> SUSPECT -> OFFLINE -> RECOVERING -> ONLINE

设计要点：
    * 连续失败达到 offline_threshold 才判 OFFLINE（FR-2.1）。
    * 连续成功达到 online_threshold 才判 RECOVERING -> ONLINE（FR-2.2）。
    * OFFLINE 后进入冷却，冷却期内不重复告警（FR-2.3）。
    * 静默时段只记录、不发通知，紧急告警可例外（FR-2.4，由调用方决定是否紧急）。

本模块只负责"是否发生状态切换 / 是否应当告警"的判定，不做网络 I/O、不落盘。
时间统一由外部传入 time.time() 浮点秒，便于测试注入。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import Enum


class WatchState(str, Enum):
    """被监控端状态。"""

    ONLINE = "ONLINE"
    SUSPECT = "SUSPECT"
    OFFLINE = "OFFLINE"
    RECOVERING = "RECOVERING"


@dataclass
class StateSnapshot:
    """可序列化的状态快照，用于持久化（FR-7.2）。"""

    state: str = WatchState.ONLINE.value
    fail_streak: int = 0
    ok_streak: int = 0
    last_probe_ts: float = 0.0
    last_probe_ok: bool | None = None
    last_error: str = ""
    last_alert_ts: float = 0.0
    alert_count: int = 0
    # 冷却期内因重复失败而被抑制的告警次数（仅记录日志，不发送）
    suppressed_count: int = 0
    # 临时静默截止时间（/wd_mute），0 表示未静默
    muted_until: float = 0.0
    # 本次离线开始时间戳（进入 OFFLINE 时记录，确认恢复后清零），用于统计与持续离线提醒
    offline_since: float = 0.0
    # 本次离线是否已被人工确认（/wd_ack 或告警按钮）；确认后停止持续提醒与升级，恢复后清除
    acked: bool = False
    # 本次离线是否已发过升级通知；恢复后清除
    escalated: bool = False
    # 已发出的多级升级级别（0 未升级；1/2... 对应 escalate_stages 第 N 级）；恢复后清零
    escalate_level: int = 0
    # 抖动抑制（flapping）：窗口内掉线次数、窗口起点、是否已判定抖动、最近恢复时间
    flap_count: int = 0
    flap_window_start: float = 0.0
    flapping: bool = False
    flap_recover_ts: float = 0.0
    # 本次离线的原因判定：target_only（本机外网正常）/ host_network（本机断网）/ unknown
    offline_cause: str = ""
    offline_cause_ts: float = 0.0

    def to_dict(self) -> dict:
        return {
            "state": self.state,
            "fail_streak": self.fail_streak,
            "ok_streak": self.ok_streak,
            "last_probe_ts": self.last_probe_ts,
            "last_probe_ok": self.last_probe_ok,
            "last_error": self.last_error,
            "last_alert_ts": self.last_alert_ts,
            "alert_count": self.alert_count,
            "suppressed_count": self.suppressed_count,
            "muted_until": self.muted_until,
            "offline_since": self.offline_since,
            "acked": self.acked,
            "escalated": self.escalated,
            "escalate_level": self.escalate_level,
            "flap_count": self.flap_count,
            "flap_window_start": self.flap_window_start,
            "flapping": self.flapping,
            "flap_recover_ts": self.flap_recover_ts,
            "offline_cause": self.offline_cause,
            "offline_cause_ts": self.offline_cause_ts,
        }

    @classmethod
    def from_dict(cls, data: dict | None) -> StateSnapshot:
        if not data:
            return cls()
        known = {f for f in cls().__dict__}
        return cls(**{k: v for k, v in data.items() if k in known})


@dataclass
class Transition:
    """一次探活后的判定结果。

    Attributes:
        state: 当前状态。
        previous: 探活前状态。
        changed: 状态是否发生了切换。
        should_alert: 是否应当发送告警（已过阈值 + 未在冷却期）。
        event: 事件类型，取值 offline / recover / None。
        suppressed: 本次是否因冷却/静默被抑制（仅记录）。
        reason: 本次探活的错误/说明，用于告警正文。
    """

    state: WatchState
    previous: WatchState
    changed: bool
    should_alert: bool
    event: str | None
    suppressed: bool
    reason: str = ""


class WatchStateMachine:
    """在线状态判定状态机。

    Args:
        offline_threshold: 连续失败多少次判定 OFFLINE，默认 3（FR-2.1）。
        online_threshold: 连续成功多少次判定恢复，默认 2（FR-2.2）。
        alert_cooldown: 告警冷却秒数，默认 600（FR-2.3）。
    """

    def __init__(
        self,
        offline_threshold: int = 3,
        online_threshold: int = 2,
        alert_cooldown: int = 600,
    ) -> None:
        # 阈值至少为 1，避免配置错误导致首次失败即告警或永不告警。
        self.offline_threshold = max(1, int(offline_threshold))
        self.online_threshold = max(1, int(online_threshold))
        self.alert_cooldown = max(0, int(alert_cooldown))
        self.snapshot = StateSnapshot()

    def load(self, data: dict | None) -> None:
        """从持久化快照恢复状态（FR-8 / AC8）。"""
        self.snapshot = StateSnapshot.from_dict(data)

    @property
    def state(self) -> WatchState:
        """当前状态枚举（对损坏数据做兜底）。"""
        try:
            return WatchState(self.snapshot.state)
        except ValueError:
            return WatchState.ONLINE

    def is_muted(self, now: float | None = None) -> bool:
        """是否处于临时静默期（/wd_mute）。

        静默记录保存在快照的 muted_until 字段中；这里只查询。
        """
        now = time.time() if now is None else now
        return float(self.snapshot.muted_until) > now

    def mute_for(self, minutes: int, now: float | None = None) -> None:
        """设置临时静默到 now + minutes。"""
        now = time.time() if now is None else now
        self.snapshot.muted_until = now + max(0, int(minutes)) * 60

    def unmute(self) -> None:
        """取消临时静默。"""
        self.snapshot.muted_until = 0.0

    def on_probe(
        self,
        ok: bool,
        *,
        reason: str = "",
        now: float | None = None,
        muted: bool = False,
        urgent: bool = False,
    ) -> Transition:
        """处理一次探活结果并推进状态机。

        Args:
            ok: 本次探活是否成功。
            reason: 失败原因/说明。
            now: 当前时间戳，测试可注入。
            muted: 当前是否处于静默（含静默时段或 /wd_mute）。
            urgent: 紧急告警例外——静默期内仍发送（FR-2.4）。

        Returns:
            Transition，描述状态切换与是否告警。
        """
        now = time.time() if now is None else now
        snap = self.snapshot
        previous = self.state
        snap.last_probe_ts = now
        snap.last_probe_ok = bool(ok)
        snap.last_error = "" if ok else str(reason)

        event: str | None = None
        should_alert = False
        suppressed = False

        if ok:
            # 成功：清空失败连击，累计成功连击。
            snap.fail_streak = 0
            snap.ok_streak += 1
            if previous in (WatchState.OFFLINE, WatchState.RECOVERING):
                # 下线/恢复中：连续 M 次成功才判定恢复（FR-2.2 / AC4）。
                # M=1 时首次成功即恢复；M>1 时先进入 RECOVERING 等待确认。
                if snap.ok_streak >= self.online_threshold:
                    snap.state = WatchState.ONLINE.value
                    event = "recover"
                    should_alert = True
                else:
                    snap.state = WatchState.RECOVERING.value
            elif previous == WatchState.SUSPECT:
                # 疑似状态下一次成功即回到 ONLINE（未曾告警，无需恢复通知，AC2）。
                snap.state = WatchState.ONLINE.value
            # ONLINE 保持。
        else:
            # 失败：清空成功连击，累计失败连击。
            snap.ok_streak = 0
            snap.fail_streak += 1
            # 直接基于连续失败计数判定，阈值语义清晰：
            # threshold=1 时首次失败即下线；threshold=3 时第 3 次失败下线（AC1）。
            if snap.fail_streak >= self.offline_threshold:
                snap.state = WatchState.OFFLINE.value
                event = "offline"
                should_alert = True
            else:
                # 未达阈值：进入/保持 SUSPECT，防止抖动误报（AC2）。
                snap.state = WatchState.SUSPECT.value

        # 冷却判定：距离上次实际告警不足 alert_cooldown 时抑制。
        if should_alert and snap.state == WatchState.OFFLINE.value:
            elapsed = now - float(snap.last_alert_ts or 0.0)
            if elapsed < self.alert_cooldown:
                should_alert = False
                suppressed = True
                snap.suppressed_count += 1

        # 静默期判定：非紧急告警在静默期内只记录、不发送（FR-2.4）。
        if should_alert and muted and not urgent:
            should_alert = False
            suppressed = True

        if should_alert:
            snap.last_alert_ts = now
            snap.alert_count += 1

        current = self.state
        return Transition(
            state=current,
            previous=previous,
            changed=current != previous,
            should_alert=should_alert,
            event=event,
            suppressed=suppressed,
            reason=snap.last_error,
        )
