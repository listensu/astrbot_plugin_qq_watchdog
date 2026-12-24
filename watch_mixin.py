"""QQ 看门狗插件 — WatchMixin（从 main.py 抽出的非装饰器方法，行为不变）。"""

from __future__ import annotations

import asyncio
import re
import time
from .dispatcher import dispatch
from .group_watch import GroupEventWatcher
from .i18n import t
from .state_machine import Transition
from .state_machine import WatchState
from .state_machine import WatchStateMachine
from .store import prune_stats
from .utils import _UNDELIVERED_TTL
from .utils import _day_key
from .utils import _empty_day
from .utils import _fmt_ts
from .utils import _is_quiet_now
from .utils import _maintenance_state
from .utils import _now_text
from .utils import _parse_hhmm
from .utils import _parse_weekdays
from .utils import _safe_int
from datetime import datetime
from typing import Any


class WatchMixin:
    """WatchMixin：只承载方法，不定义 __init__；由 main.QQWatchdogPlugin 多继承。"""

    # 以下成员由 QQWatchdogPlugin.__init__ 或其他 Mixin 提供：仅作类型声明，运行期不赋值。
    _group_watcher: Any
    _reports_task: Any
    _breaker: Any
    _build_notifiers: Any
    _cfg: Any
    _emit_aggregate_alert: Any
    _emit_alert: Any
    _extra_probes: Any
    _extra_sms: Any
    _get_locale_for: Any
    _maybe_usage_push: Any
    _persist_target_state: Any
    _primary_target: Any
    _render_daily_summary: Any
    _render_weekly_summary: Any
    _resolve_platform_id: Any
    _send_rendered: Any
    _stop_event: Any
    _targets: Any
    logger: Any
    probe: Any
    sm: Any
    store: Any

    async def _watch_loop(self) -> None:
        """周期探活主循环：单次异常不影响下一轮（FR-8.1）。"""
        # 先让 AstrBot 完成平台加载，避免刚启动时误判下线。
        await asyncio.sleep(5)
        while not self._stop_event.is_set():
            interval = max(5, int(self._cfg("probe_interval", 10)))
            try:
                self._record_system_history()
                schedule_balance = getattr(self, "_schedule_balance_refresh", None)
                if callable(schedule_balance):
                    schedule_balance()
                if self._cfg("enabled", True):
                    await self._run_probe_cycle()
                else:
                    self._spawn_scheduled_reports()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                self.logger.error("探活周期异常: %s: %s", type(exc).__name__, exc)
            finally:
                # 统一把延迟写入的簿记（stats/meta）落盘，一周期一次。
                self.store.flush()
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=interval)
            except asyncio.TimeoutError:
                pass

    async def _run_probe_cycle(self) -> None:
        """对所有监控目标各执行一次探活 → 状态推进 → 告警。"""
        actions: list[tuple[str, str, WatchStateMachine]] = []
        actions.extend(
            await self._run_target_cycle(self._primary_target, self.sm, self.probe)
        )
        for target, sm in self._extra_sms.items():
            probe = self._extra_probes.get(target)
            if probe is None:
                continue
            try:
                actions.extend(await self._run_target_cycle(target, sm, probe))
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - 单目标异常不影响其他目标
                self.logger.error(
                    "目标 %s 探活周期异常: %s: %s", target, type(exc).__name__, exc
                )
        await self._dispatch_cycle_actions(actions)
        # 恢复时优先补发此前未送达的告警；其余周期按退避节奏重试。
        recovered = any(ev == "recover" for ev, _, _ in actions)
        await self._flush_undelivered(force=recovered)
        try:
            await self._check_group_events()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 群事件巡检失败不影响主监控
            self.logger.warning("群事件巡检异常: %s: %s", type(exc).__name__, exc)
        self._spawn_scheduled_reports()

    async def _run_target_cycle(
        self, target: str, sm: WatchStateMachine, probe: Any
    ) -> list[tuple[str, str, WatchStateMachine]]:
        """对单个目标执行一次探活 → 状态推进；返回本轮待发告警动作列表。"""
        # 平台实例可能在 initialize 之后才加载完成，每轮动态解析实例 ID。
        probe.platform_id = self._resolve_platform_id(target)
        result = await probe.probe()
        maintenance = self._maintenance_active()
        muted = sm.is_muted() or self._quiet_now() or maintenance
        # 下线告警视为紧急：静默时段仍可发送（可配置）；计划维护窗口内一律不发。
        urgent = result is not None and not result.ok
        urgent_ok = (
            urgent
            and bool(self._cfg("quiet_urgent_exception", True))
            and not maintenance
        )
        prev_last_alert = float(sm.snapshot.last_alert_ts or 0.0)
        prev_alert_count = int(sm.snapshot.alert_count or 0)
        transition = sm.on_probe(
            result.ok,
            reason=result.reason,
            muted=muted,
            urgent=urgent_ok,
        )
        now = time.time()
        event_duration = self._record_transition_stats(transition, sm, target)

        if transition.event == "recover":
            # 恢复后清除本次离线的确认/升级级别与归因，下次掉线重新计时。
            sm.snapshot.acked = False
            sm.snapshot.escalated = False
            sm.snapshot.escalate_level = 0
            sm.snapshot.offline_cause = ""
            sm.snapshot.offline_cause_ts = 0.0

        if transition.changed:
            self.logger.info(
                "状态 %s -> %s（target=%s, %s, method=%s）",
                transition.previous.value,
                transition.state.value,
                target,
                "fail=%d" % sm.snapshot.fail_streak,
                result.method,
            )
        if transition.suppressed:
            self.logger.info("告警被抑制（冷却/静默）")

        # ---- 抖动抑制（flapping）：窗口内反复掉线合并为一次抖动告警 ----
        snap = sm.snapshot
        flap_window = _safe_int(self._cfg("flap_window", 0), 0)
        flap_hits = max(2, _safe_int(self._cfg("flap_hits", 3), 3))
        flap_enabled = flap_window > 0
        suppressed_by_flap = False
        flap_notice = False
        calm_recover = False
        if not flap_enabled and snap.flapping:
            snap.flapping = False
            snap.flap_count = 0
            snap.flap_window_start = 0.0
            snap.flap_recover_ts = 0.0
        if flap_enabled:
            if transition.event == "offline":
                ws = float(snap.flap_window_start or 0.0)
                if ws <= 0 or (now - ws) > flap_window:
                    snap.flap_window_start = now
                    snap.flap_count = 1
                else:
                    snap.flap_count = int(snap.flap_count or 0) + 1
                if not snap.flapping and int(snap.flap_count) >= flap_hits:
                    snap.flapping = True
                    flap_notice = True
                if snap.flapping:
                    suppressed_by_flap = True
                    snap.flap_recover_ts = 0.0
            elif transition.event == "recover" and snap.flapping:
                suppressed_by_flap = True
                snap.flap_recover_ts = now
            elif sm.state == WatchState.ONLINE and snap.flapping:
                rts = float(snap.flap_recover_ts or 0.0)
                if rts > 0 and (now - rts) >= flap_window:
                    # 稳定在线满一个窗口：发一条恢复通知并清零抖动标记。
                    snap.flapping = False
                    snap.flap_count = 0
                    snap.flap_window_start = 0.0
                    snap.flap_recover_ts = 0.0
                    calm_recover = True

        # 持续离线（探活前已是 OFFLINE）：是否重发交给 repeat_alert_interval / 升级策略，
        # 回滚状态机冷却到期时记账的 last_alert_ts/alert_count，避免“没发送却算最近告警”。
        continued_offline = (
            transition.previous == WatchState.OFFLINE and sm.state == WatchState.OFFLINE
        )
        alert_event = transition.event if transition.should_alert else None
        if alert_event and continued_offline:
            alert_event = None
            sm.snapshot.last_alert_ts = prev_last_alert
            sm.snapshot.alert_count = prev_alert_count
        if flap_notice:
            alert_event = "flap" if (not muted or urgent_ok) else None
            if alert_event:
                sm.snapshot.last_alert_ts = now
                sm.snapshot.alert_count += 1
        elif suppressed_by_flap and alert_event in ("offline", "recover"):
            # 抖动期间抑制重复的掉线/恢复通知，并回滚状态机记账。
            alert_event = None
            sm.snapshot.last_alert_ts = prev_last_alert
            sm.snapshot.alert_count = prev_alert_count

        # 离线归因：每个离线周期只检测一次本机外网连通性（区分适配器异常与本机断网）。
        if sm.state == WatchState.OFFLINE and not sm.snapshot.offline_cause:
            await self._resolve_offline_cause(sm)

        # 持久化快照（每次探活都写，保证 last_probe 等字段最新）。
        self._persist_target_state(target, sm)
        if transition.changed:
            self.store.append_event(
                {
                    "kind": "probe",
                    "target": target,
                    "ok": result.ok,
                    "method": result.method,
                    "reason": result.reason,
                    "state": transition.state.value,
                    "changed": True,
                    "duration": event_duration,
                }
            )

        actions: list[tuple[str, str, WatchStateMachine]] = []
        if alert_event:
            actions.append((alert_event, target, sm))
        elif calm_recover:
            actions.append(("recover", target, sm))
        elif continued_offline:
            if self._repeat_alert_due(now, muted, sm):
                actions.append(("repeat", target, sm))
                sm.snapshot.last_alert_ts = time.time()
                sm.snapshot.alert_count += 1
                self._persist_target_state(target, sm)
            nxt = self._next_escalation(now, muted=muted, sm=sm)
            if nxt is not None:
                level, _chans = nxt
                actions.append(("escalate", target, sm))
                sm.snapshot.escalate_level = level
                sm.snapshot.escalated = True
                sm.snapshot.last_alert_ts = time.time()
                sm.snapshot.alert_count += 1
                self._persist_target_state(target, sm)
        return actions

    async def _dispatch_cycle_actions(
        self, actions: list[tuple[str, str, WatchStateMachine]]
    ) -> None:
        """发送本轮告警动作；同轮多个目标同时 offline/recover 可合并为一条汇总。"""
        if not actions:
            return
        aggregate = bool(self._cfg("aggregate_alerts", True))
        remaining = list(actions)
        if aggregate:
            for event in ("offline", "recover"):
                batch = [a for a in remaining if a[0] == event]
                if len(batch) >= 2:
                    await self._emit_aggregate_alert(event, batch)
                    batch_ids = {id(a) for a in batch}
                    remaining = [a for a in remaining if id(a) not in batch_ids]
        for event, target, sm in remaining:
            if event == "escalate":
                await self._emit_alert(
                    event,
                    target=target,
                    sm=sm,
                    channels=self._escalate_channels_for(
                        int(sm.snapshot.escalate_level or 0)
                    ),
                )
            else:
                await self._emit_alert(event, target=target, sm=sm)

    # ------------------------------------------------------------------
    # 统计 / 持续离线提醒 / 未送达补发
    # ------------------------------------------------------------------
    def _record_transition_stats(
        self,
        transition: Transition,
        sm: WatchStateMachine | None = None,
        target: str | None = None,
    ) -> float:
        """累计按目标、按天的掉线/恢复统计；返回本次恢复对应的离线时长（秒）。"""
        sm = sm or self.sm
        target = target or self._primary_target
        now = time.time()
        stats = self.store.get_stats()
        buckets = stats.get("targets")
        if not isinstance(buckets, dict):
            buckets = {}
        # 兼容旧版「单目标统计直接放顶层」的数据：迁入主目标桶。
        if any(k in stats for k in ("days", "last_offline_ts", "last_recover_ts")):
            legacy = {
                k: stats.get(k)
                for k in ("days", "last_offline_ts", "last_recover_ts")
                if stats.get(k) is not None
            }
            if legacy:
                bucket0 = buckets.setdefault(self._primary_target, {})
                for k, v in legacy.items():
                    bucket0.setdefault(k, v)
            for k in ("days", "last_offline_ts", "last_recover_ts"):
                stats.pop(k, None)
        bucket = buckets.setdefault(target, {})
        days = bucket.get("days")
        if not isinstance(days, dict):
            days = {}
        duration = 0.0
        if transition.changed and transition.state == WatchState.OFFLINE:
            # 仅首次进入离线时计数；RECOVERING 反复回到 OFFLINE 不重复计数。
            if float(sm.snapshot.offline_since or 0.0) <= 0:
                sm.snapshot.offline_since = now
                day = days.setdefault(_day_key(now), _empty_day())
                day["offline_count"] = int(day.get("offline_count", 0)) + 1
                bucket["last_offline_ts"] = now
        elif transition.event == "recover":
            start_ts = float(sm.snapshot.offline_since or 0.0) or float(
                sm.snapshot.last_alert_ts or 0.0
            )
            if start_ts > 0:
                duration = max(0.0, now - start_ts)
                if duration > 0:
                    day = days.setdefault(_day_key(start_ts), _empty_day())
                    day["offline_seconds"] = (
                        float(day.get("offline_seconds", 0.0)) + duration
                    )
                    day["max_offline_seconds"] = max(
                        float(day.get("max_offline_seconds", 0.0)), duration
                    )
                    day["recover_count"] = int(day.get("recover_count", 0)) + 1
                    day["recover_sum_seconds"] = (
                        float(day.get("recover_sum_seconds", 0.0)) + duration
                    )
            sm.snapshot.offline_since = 0.0
            bucket["last_recover_ts"] = now
        # 先把本地 days 写回桶（days 可能是新建的空字典），再统一裁剪：
        # 所有目标桶过期天 + 失效目标桶 + 桶总数上限（防换目标后旧桶永久堆积）。
        bucket["days"] = days
        buckets[target] = bucket
        stats["targets"] = buckets
        prune_stats(stats, set(self._targets) | {target}, now=now)
        self.store.set_stats(stats)
        return duration

    def _stats_bucket(self, target: str | None = None) -> dict[str, Any]:
        """读取某目标的统计桶（兼容旧版顶层统计视图）。"""
        stats = self.store.get_stats()
        buckets = stats.get("targets")
        bucket = (
            buckets.get(target or self._primary_target)
            if isinstance(buckets, dict)
            else None
        )
        if isinstance(bucket, dict):
            return bucket
        if isinstance(stats.get("days"), dict):
            return {
                "days": stats.get("days") or {},
                "last_offline_ts": stats.get("last_offline_ts", 0.0),
                "last_recover_ts": stats.get("last_recover_ts", 0.0),
            }
        return {}

    def _offline_duration_seconds(self, sm: WatchStateMachine | None = None) -> float:
        """本轮离线已持续的秒数（告警/提醒用）。"""
        sm = sm or self.sm
        start = float(sm.snapshot.offline_since or 0.0) or float(
            sm.snapshot.last_alert_ts or 0.0
        )
        if start <= 0:
            return 0.0
        return max(0.0, time.time() - start)

    def _repeat_alert_due(
        self, now: float, muted: bool = False, sm: WatchStateMachine | None = None
    ) -> bool:
        """是否该发“持续离线提醒”：间隔可配（0=关闭）；静默期不发。"""
        sm = sm or self.sm
        if muted or sm.state != WatchState.OFFLINE or sm.snapshot.acked:
            return False
        try:
            interval = int(self._cfg("repeat_alert_interval", 0) or 0)
        except (TypeError, ValueError):
            interval = 0
        if interval <= 0:
            return False
        last = float(sm.snapshot.last_alert_ts or 0.0)
        return last > 0 and (now - last) >= interval

    def _escalate_channels(self) -> list[str]:
        """单级升级通知使用的手动/旧配置渠道列表；空列表=沿用全部启用渠道。"""
        raw = self._cfg("escalate_channels", [])
        if isinstance(raw, str):
            raw = re.split(r"[,，;；\s]+", raw)
        if not isinstance(raw, (list, tuple)):
            return []
        return [str(x).strip() for x in raw if str(x).strip()]

    def _parse_escalate_stages(self) -> tuple[list[tuple[int, list[str]]], list[str]]:
        """解析多级升级链，返回 (stages, errors)。

        stages 每项为 ``(延迟秒数, 渠道列表)``，按延迟升序。``escalate_stages``
        非空时生效；为空且 ``escalate_after>0`` 时退化为单级旧配置。
        """
        raw = self._cfg("escalate_stages", [])
        items: list[Any] = []
        if isinstance(raw, str):
            lines = [x.strip() for x in raw.replace("；", "\n").splitlines()]
            lines = [x for x in lines if x]
            if len(lines) <= 1:
                lines = [x.strip() for x in re.split(r"[,，;；]", raw) if x.strip()]
            items = lines
        elif isinstance(raw, (list, tuple)):
            items = list(raw)
        stages: list[tuple[int, list[str]]] = []
        errors: list[str] = []
        for item in items:
            text = str(item).strip()
            if not text:
                continue
            if ":" not in text:
                errors.append(f"{text}（应为 延迟秒数:渠道1,渠道2）")
                continue
            delay_s, chans_s = text.split(":", 1)
            try:
                delay = int(str(delay_s).strip())
            except (TypeError, ValueError):
                errors.append(f"{text}（延迟秒数无效）")
                continue
            if delay <= 0:
                errors.append(f"{text}（延迟秒数需大于 0）")
                continue
            chans = [c.strip() for c in re.split(r"[,，/|]", chans_s) if c.strip()]
            stages.append((delay, chans))
        stages.sort(key=lambda x: x[0])
        if not items:
            after = _safe_int(self._cfg("escalate_after", 0), 0)
            if after > 0:
                stages = [(after, self._escalate_channels())]
        return stages, errors

    def _escalate_channels_for(self, level: int) -> list[str]:
        """第 level 级升级通知使用的渠道；找不到时回退旧配置。"""
        stages, _ = self._parse_escalate_stages()
        if 1 <= level <= len(stages):
            return stages[level - 1][1]
        return self._escalate_channels()

    def _next_escalation(
        self,
        now: float,
        muted: bool = False,
        sm: WatchStateMachine | None = None,
    ) -> tuple[int, list[str]] | None:
        """返回下一级待发升级 (级别, 渠道)，无则 None；支持多级链。"""
        sm = sm or self.sm
        if muted or sm.state != WatchState.OFFLINE or sm.snapshot.acked:
            return None
        stages, _ = self._parse_escalate_stages()
        if not stages:
            return None
        cur = int(sm.snapshot.escalate_level or 0)
        if sm.snapshot.escalated and cur <= 0:
            # 兼容旧快照只记录了 escalated 的情况，视为已发过第 1 级。
            cur = 1
        start = float(sm.snapshot.offline_since or 0.0) or float(
            sm.snapshot.last_alert_ts or 0.0
        )
        if start <= 0:
            return None
        elapsed = now - start
        target_idx: int | None = None
        for idx in range(cur, len(stages)):
            after, _chans = stages[idx]
            if elapsed >= after:
                target_idx = idx
        if target_idx is None:
            return None
        return target_idx + 1, stages[target_idx][1]

    def _quiet_now(self, now: Any = None) -> bool:
        """当前是否处于静默（支持多段时段、生效星期、全天静默日期）。"""
        return _is_quiet_now(
            str(self._cfg("quiet_hours", "") or ""),
            self._cfg("quiet_weekdays", []),
            self._cfg("quiet_dates", []),
            now,
        )

    def _maintenance_now(self, now: Any = None) -> tuple[bool, datetime | None]:
        """当前是否处于计划维护窗口内；返回 (是否生效, 结束时间)。"""
        return _maintenance_state(self._cfg("maintenance_windows", ""), now)

    def _maintenance_active(self, now: Any = None) -> bool:
        """当前是否处于计划维护窗口（期间暂停所有告警）。"""
        return self._maintenance_now(now)[0]

    def _record_system_history(self) -> None:
        """探活周期追加一个服务器指标趋势点（失败不影响主循环）。"""
        sampler = getattr(self, "_sys_sampler", None)
        if sampler is None:
            return
        try:
            sampler.sample_history()
        except Exception as exc:  # noqa: BLE001 - 趋势采样失败不影响监控
            self.logger.warning("记录系统趋势采样失败: %s: %s", type(exc).__name__, exc)

    async def _resolve_offline_cause(self, sm: WatchStateMachine | None = None) -> str:
        """探测本机外网连通性并记录离线归因（每个离线周期一次）。"""
        sm = sm or self.sm
        snap = sm.snapshot
        code = "unknown"
        if bool(self._cfg("connectivity_check_enable", True)):
            try:
                from .probe import check_external_connectivity

                result = await check_external_connectivity(
                    self._cfg("connectivity_check_urls", ""),
                    float(self._cfg("connectivity_timeout", 3) or 3),
                )
                if result.reachable is True:
                    code = "target_only"
                elif result.reachable is False:
                    code = "host_network"
                self.logger.info("离线归因：%s（%s）", code, result.reason or "—")
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - 归因失败按未判定处理
                self.logger.warning("离线归因探测异常: %s: %s", type(exc).__name__, exc)
        snap.offline_cause = code
        snap.offline_cause_ts = time.time()
        return code

    def _spawn_scheduled_reports(self) -> None:
        """在后台任务中检查定时推送，避免推送耗时阻塞探活主循环。

        同时只允许一个后台检查任务（单飞）；任务未结束时后续周期直接跳过，
        由下一个周期再检查，不会重复发送（各定时任务本身按日期去重）。
        """
        task = getattr(self, "_reports_task", None)
        if task is not None and not task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        try:
            self._reports_task = loop.create_task(self._run_scheduled_reports())
        except Exception:  # noqa: BLE001 - 创建后台任务失败不影响主循环
            self._reports_task = None

    async def _run_scheduled_reports(self) -> None:
        """后台定时推送入口：异常只记录，不影响探活。"""
        try:
            await self._maybe_scheduled_reports()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            self.logger.warning("定时推送任务异常: %s: %s", type(exc).__name__, exc)
        finally:
            # 推送完成即落盘去重标记，避免重启后重复发送。
            try:
                self.store.flush()
            except Exception as exc:  # noqa: BLE001
                self.logger.warning(
                    "定时推送后落盘失败: %s: %s", type(exc).__name__, exc
                )

    async def _maybe_scheduled_reports(self, now: datetime | None = None) -> None:
        """发送到点的每日摘要 / 周报（单类异常不影响另一类）。"""
        jobs = (
            ("每日摘要", self._maybe_daily_summary),
            ("周报", self._maybe_weekly_summary),
            ("用量推送", self._maybe_usage_push),
        )
        for label, fn in jobs:
            try:
                await fn(now)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                self.logger.warning("%s异常: %s: %s", label, type(exc).__name__, exc)

    async def _maybe_weekly_summary(self, now: datetime | None = None) -> bool:
        """到点后每周发送一次近 7/30 天周报；已发过返回 False。"""
        if not bool(self._cfg("weekly_summary_enable", False)):
            return False
        weekdays = _parse_weekdays(self._cfg("weekly_summary_weekday", "mon"))
        if not weekdays:
            weekdays = {0}
        parsed = _parse_hhmm(self._cfg("weekly_summary_time", "09:00"))
        if parsed is None:
            return False
        now = now or datetime.now()
        if now.weekday() not in weekdays:
            return False
        if (now.hour, now.minute) < parsed:
            return False
        today = now.strftime("%Y-%m-%d")
        meta = self.store.get_meta()
        if meta.get("weekly_summary_date") == today:
            return False
        title, body = await self._render_weekly_summary(now)
        await self._send_rendered("weekly", title, body, "weekly")
        meta["weekly_summary_date"] = today
        self.store.set_meta(meta)
        self.logger.info("已发送周报（%s）", today)
        return True

    def _undelivered_retry_base(self) -> int:
        """自动补发的基础间隔（秒）；0 表示不自动补发。"""
        try:
            return max(0, int(self._cfg("undelivered_retry_interval", 300) or 0))
        except (TypeError, ValueError):
            return 300

    async def _flush_undelivered(self, *, force: bool = False) -> dict[str, int]:
        """尝试补发未送达告警队列。

        自动模式（force=False）受 ``undelivered_retry_interval`` 控制：间隔为 0
        不自动补发；每失败一次按 2 倍指数退避；超过 24 小时丢弃。
        force=True（恢复后 / 手动 /wd_resend）立即尝试，不受退避限制。
        """
        counts = {"delivered": 0, "failed": 0, "expired": 0, "pending": 0}
        items = self.store.pending_undelivered()
        if not items:
            return counts
        base = self._undelivered_retry_base()
        if not force and base <= 0:
            counts["pending"] = len(items)
            return counts
        notifiers = self._build_notifiers()
        now = time.time()
        mode = str(self._cfg("dispatch_mode", "sequential"))
        retries = int(self._cfg("channel_retries", 2))
        keep: list[dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            ts = float(item.get("ts", 0.0) or 0.0)
            attempts = int(item.get("attempts", 0) or 0)
            last_try = float(item.get("last_try_ts", 0.0) or 0.0)
            if ts > 0 and now - ts > _UNDELIVERED_TTL:
                counts["expired"] += 1
                self.logger.warning(
                    "未送达告警已超过 24 小时，放弃补发（event=%s）",
                    item.get("event", "?"),
                )
                continue
            if not force and base > 0:
                anchor = last_try if last_try > 0 else ts
                if anchor > 0 and (now - anchor) < base * (2**attempts):
                    keep.append(item)
                    continue
            if not notifiers:
                keep.append(item)
                continue
            result = None
            try:
                result = await dispatch(
                    notifiers,
                    str(item.get("title", "")),
                    str(item.get("text", "")),
                    mode=mode,
                    retries=retries,
                    breaker=self._breaker,
                )
            except Exception as exc:  # noqa: BLE001
                self.logger.warning(
                    "补发未送达告警异常: %s: %s", type(exc).__name__, exc
                )
            if result is not None and result.ok:
                counts["delivered"] += 1
                self.logger.info(
                    "已补发未送达告警（event=%s，渠道 %s）",
                    item.get("event", "?"),
                    ", ".join(result.delivered),
                )
                self.store.append_event(
                    {
                        "kind": "resend",
                        "event": item.get("event", ""),
                        "delivered": result.delivered,
                        "ok": True,
                    }
                )
            else:
                counts["failed"] += 1
                updated = dict(item)
                updated["attempts"] = attempts + 1
                updated["last_try_ts"] = now
                keep.append(updated)
        self.store.set_undelivered(keep)
        counts["pending"] = len(keep)
        return counts

    def _history_events(self, limit: int = 10) -> list[dict[str, Any]]:
        """返回最近的状态切换事件（最新在前）。"""
        events = self.store.load().get("events")
        if not isinstance(events, list):
            return []
        transitions = [
            e
            for e in events
            if isinstance(e, dict) and e.get("kind") == "probe" and e.get("changed")
        ]
        return list(reversed(transitions))[: max(1, limit)]

    # ------------------------------------------------------------------
    # 事件级检测（群事件）与每日摘要
    # ------------------------------------------------------------------
    def _ensure_group_watcher(self) -> GroupEventWatcher | None:
        """按需构造群事件巡检器；未启用/缺少配置时返回 None。"""
        if not bool(self._cfg("check_group_events", False)):
            return None
        base = str(self._cfg("http_status_url", "") or "").strip()
        if not base:
            return None
        raw = self._cfg("watch_groups", [])
        if isinstance(raw, str):
            raw = re.split(r"[,，;；\s]+", raw)
        groups = (
            [str(g).strip() for g in raw if str(g).strip()]
            if isinstance(raw, (list, tuple))
            else []
        )
        if not groups:
            return None
        if self._group_watcher is None:
            self._group_watcher = GroupEventWatcher(
                base,
                groups,
                timeout=float(self._cfg("probe_timeout", 3) or 3),
                token=str(self._cfg("http_token", "") or ""),
            )
        return self._group_watcher

    async def _check_group_events(self) -> None:
        """执行一次群事件巡检并发送专项告警（不经过状态机）。"""
        watcher = self._ensure_group_watcher()
        if watcher is None:
            return
        events = await watcher.check()
        if not events:
            return
        umo = str(self._cfg("platform_umo", "") or "") or None
        locale = await self._get_locale_for(umo)
        for ev in events:
            kind = str(ev.get("kind", ""))
            group = str(ev.get("group", ""))
            if kind == "group_gone":
                title = t("alert_title_group_gone", locale, group=group)
                body = t("alert_group_gone", locale, group=group, time=_now_text())
            elif kind == "group_back":
                title = t("alert_title_group_back", locale, group=group)
                body = t("alert_group_back", locale, group=group, time=_now_text())
            elif kind == "muted":
                title = t("alert_title_muted", locale, group=group)
                body = t(
                    "alert_muted",
                    locale,
                    group=group,
                    until=_fmt_ts(ev.get("until")),
                    time=_now_text(),
                )
            elif kind == "unmuted":
                title = t("alert_title_unmuted", locale, group=group)
                body = t("alert_unmuted", locale, group=group, time=_now_text())
            else:
                continue
            self.logger.info("群事件：%s group=%s", kind, group)
            await self._send_rendered(f"group:{kind}", title, body, f"group:{group}")

    async def _maybe_daily_summary(self, now: datetime | None = None) -> bool:
        """到点后每天发送一次昨日/近 7 天摘要；已发过返回 False。"""
        if not bool(self._cfg("daily_summary_enable", False)):
            return False
        parsed = _parse_hhmm(self._cfg("daily_summary_time", "08:00"))
        if parsed is None:
            return False
        now = now or datetime.now()
        if (now.hour, now.minute) < parsed:
            return False
        today = now.strftime("%Y-%m-%d")
        meta = self.store.get_meta()
        if meta.get("daily_summary_date") == today:
            return False
        title, body = await self._render_daily_summary(now)
        await self._send_rendered("daily", title, body, "daily")
        meta["daily_summary_date"] = today
        self.store.set_meta(meta)
        self.logger.info("已发送每日摘要（%s）", today)
        return True
