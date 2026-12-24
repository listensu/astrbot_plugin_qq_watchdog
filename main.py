"""AstrBot QQ 看门狗插件。

在被监控端（默认 QQ aiocqhttp / OneBot v11）掉线、恢复时，
按配置通过平台会话 / 邮件 / Webhook / 企业微信 / 钉钉 / Bark / Server酱 / Telegram 等渠道发出告警，全程可配置、可手动验证、
可追溯。详见 README.md。

架构（§6.1）::

    周期探活(probe) -> 状态机(WatchStateMachine) -> 模板渲染 -> 分发(dispatch)
         -> 落盘(WatchStore) + 日志
    命令 /wd_* -> 绑定 UMO / 手动测试 / 静默 / 开关
"""

from __future__ import annotations

from collections.abc import AsyncGenerator

import asyncio
import json
import time
from .dispatcher import ChannelBreaker
from .dispatcher import dispatch
from .group_watch import GroupEventWatcher
from .i18n import AGGREGATE_FIELDS
from .i18n import ALERT_FIELDS
from .i18n import format_duration
from .i18n import probe_method_label
from .i18n import t
from .i18n import unknown_template_fields
from .probe import PlatformProbe
from .probe import parse_service_targets
from .state_machine import WatchState
from .state_machine import WatchStateMachine
from .store import WatchStore
from .sysinfo import SystemSampler
from .utils import CHANNEL_CATALOG
from .utils import PLUGIN_NAME
from .utils import _KV_BINDINGS_KEY  # noqa: F401  重导出：兼容旧引用/测试
from .utils import _KV_SECRET_FP_KEY  # noqa: F401
from .utils import _UNDELIVERED_TTL  # noqa: F401
from .utils import _day_key
from .utils import _empty_day  # noqa: F401
from .utils import _fmt_ts
from .utils import _in_quiet_hours  # noqa: F401
from .utils import _is_quiet_now  # noqa: F401
from .utils import _maintenance_config_error
from .utils import _metrics_label  # noqa: F401
from .utils import _now_text  # noqa: F401
from .utils import _parse_hhmm
from .utils import _parse_weekdays  # noqa: F401
from .utils import _quiet_config_error
from .utils import _safe_int
from .utils import _sum_days
from .utils import format_bytes
from .utils import normalize_channel_name
from .utils import md5_fingerprint
from .utils import prune_channel_tests
from astrbot.api import AstrBotConfig
from astrbot.api.event import AstrMessageEvent
from astrbot.api.event import filter
from astrbot.api.star import Context
from astrbot.api.star import Star
from astrbot.api.star import StarTools
from datetime import datetime
from typing import Any
from .alert_mixin import AlertMixin
from .balance import build_balance_queries
from .balance_mixin import BalanceMixin
from .config_mixin import ConfigMixin
from .usage_mixin import UsageMixin
from .watch_mixin import WatchMixin
from .web_mixin import WebMixin

# 中文命令别名（与英文 /wd_* 一一对应，均走同一处理器与管理员校验）。
# 统一用 /看门狗 前缀，避免 /状态、/统计 等裸短名与其他插件冲突。
COMMAND_ALIASES: dict[str, set[str]] = {
    "wd_status": {"看门狗状态"},
    "wd_sys": {"看门狗系统"},
    "wd_balance": {"看门狗余额"},
    "wd_usage": {"词元用量"},
    "wd_probe": {"看门狗探测"},
    "wd_list": {"看门狗列表"},
    "wd_bind": {"看门狗绑定"},
    "wd_test": {"看门狗测试"},
    "wd_mute": {"看门狗静默"},
    "wd_resend": {"看门狗补发"},
    "wd_history": {"看门狗历史"},
    "wd_stats": {"看门狗统计"},
    "wd_code": {"看门狗指纹"},
    "wd_ack": {"看门狗确认"},
    "wd_report": {"看门狗报告"},
    "wd_diag": {"看门狗诊断"},
    "wd_check": {"看门狗检查"},
    "wd_export": {"看门狗导出"},
    "wd_on": {"看门狗开启"},
    "wd_off": {"看门狗关闭"},
    "wd_help": {"看门狗帮助"},
}


class QQWatchdogPlugin(
    ConfigMixin, WatchMixin, AlertMixin, WebMixin, BalanceMixin, UsageMixin, Star
):
    """监控 OneBot/aiocqhttp 在线状态的多渠道告警插件。

    装饰器命令与生命周期钩子必须留在本模块类体（框架按 fn.__module__ 绑定
    star_map，terminate 按 __dict__ 检测）；其余方法在各 Mixin 中。
    """

    def __init__(self, context: Context, config: AstrBotConfig | None = None) -> None:
        # 官方写法：super().__init__(context) 后自行持有 config（Star.__init__ 忽略 config 参数）。
        super().__init__(context)
        self.context = context
        # 框架总会注入插件 config；独立测试时可注入轻量 dict 适配器。
        # 绝不用 AstrBotConfig() 无参构造兜底——那会读写全局默认配置，产生副作用。
        self.config = config if config is not None else {}
        self._task: asyncio.Task | None = None
        self._reports_task: asyncio.Task | None = None
        self._stop_event = asyncio.Event()
        # 会话绑定内存缓存：由官方 KV 存储加载，兼容旧 state.json（见 _load_bindings）。
        self._bindings: dict[str, str] = {}
        self._binding_meta: dict[str, dict[str, Any]] = {}
        # 用户输入敏感值的 MD5 指纹（只存摘要，不存原值）。
        self._secret_fp: str = ""
        # 每个 watch_target 上次解析出的平台实例 ID：仅首次或变化时输出提示，避免每轮探活刷屏。
        self._last_resolved_platform: dict[str, str] = {}

        # 一次性迁移：旧嵌套 channels 配置 -> 新扁平字段（保留用户已填参数）。
        self._migrate_legacy_config()

        # 数据目录：FR-7 与官方「存储大文件规范」要求写
        # data/plugin_data/<plugin_name>/，始终使用 StarTools.get_data_dir。
        # 参数优先用框架注入的 self.name（star_manager 在实例化前 setattr 注入，
        # 值等于 metadata.name）；独立实例化（单测）无注入时用模块常量兜底，
        # 仍走同一 API，绝不回退到插件自身目录。
        plugin_name = getattr(self, "name", None) or PLUGIN_NAME
        data_dir = StarTools.get_data_dir(plugin_name)
        self.store = WatchStore(data_dir)
        # 服务器状态采集器：看板顶部「服务器状态」与 Prometheus 指标共用；构造时预热 CPU 基线。
        self._sys_sampler = SystemSampler(data_dir)

        # 渠道熔断器：单渠道连续失败达阈值后临时跳过（内存态）。
        self._breaker = ChannelBreaker(
            threshold=_safe_int(self._cfg("channel_breaker_threshold", 3), 3),
            cooldown=_safe_int(self._cfg("channel_breaker_cooldown", 300), 300),
        )
        # 看板单渠道测试的最近结果（持久化到 state.json）：channel -> {ts, ok, delivered, failed}
        self._channel_test_results: dict[str, dict[str, Any]] = prune_channel_tests(
            self.store.get_channel_tests(),
            {key for key, _label in CHANNEL_CATALOG},
        )
        # 平台监控目标：watch_targets 非空时覆盖 watch_target；首项为主目标（self.sm/self.probe）。
        self._platform_targets = self._configured_targets()
        # 通用服务探活目标（HTTP/TCP）：与平台目标共用状态机、告警与统计。
        self._service_specs, self._service_config_errors = parse_service_targets(
            self._cfg("service_targets", [])
        )
        self._service_spec_by_label = {sp.label: sp for sp in self._service_specs}
        self._targets = list(self._platform_targets)
        for spec in self._service_specs:
            if spec.label in self._targets:
                self._service_config_errors.append(
                    f"服务目标名称与平台目标重复：{spec.label}"
                )
                self._service_spec_by_label.pop(spec.label, None)
                continue
            self._targets.append(spec.label)
        self._primary_target = self._platform_targets[0]
        self.sm = self._new_state_machine()
        self.sm.load(self._load_target_state(self._primary_target))
        self._extra_sms: dict[str, WatchStateMachine] = {}
        for extra_target in self._targets[1:]:
            extra_sm = self._new_state_machine()
            extra_sm.load(self._load_target_state(extra_target))
            self._extra_sms[extra_target] = extra_sm
        self._extra_probes: dict[str, Any] = {}
        # 群消息活跃度基线（多个探活器共享：消息事件写入，探活时读取）。
        self._group_last_msg: dict[str, float] = {}
        # 群事件巡检器（按需延迟创建，首次巡检只建基线）。
        self._group_watcher: GroupEventWatcher | None = None
        self.probe: Any = None
        self._init_probe()

    # ------------------------------------------------------------------
    # 配置读取
    # ------------------------------------------------------------------
    async def initialize(self) -> None:
        """启动后台探活任务。"""
        await self._load_bindings()
        # 把用户输入的授权码按 MD5 同步为指纹（只存摘要）。
        await self._load_secret_fingerprint()
        self._init_probe()
        if self._service_config_errors:
            self.logger.warning(
                "service_targets 配置问题：%s", "；".join(self._service_config_errors)
            )
        self._register_web_api()
        self._stop_event.clear()
        if self._task and not self._task.done():
            self._task.cancel()
        self._task = asyncio.create_task(self._watch_loop(), name="qq-watchdog")
        self.logger.info(
            "已启动监控：targets=%s interval=%ss",
            ", ".join(self._targets),
            self._cfg("probe_interval", 10),
        )

    async def terminate(self) -> None:
        """取消后台任务，避免重载后重复运行。"""
        self._stop_event.set()
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
            self._task = None
        bal_task = getattr(self, "_balance_task", None)
        if bal_task and not bal_task.done():
            bal_task.cancel()
            try:
                await bal_task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self._balance_task = None
        usage_task = getattr(self, "_usage_task", None)
        if usage_task and not usage_task.done():
            usage_task.cancel()
            try:
                await usage_task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self._usage_task = None
        reports_task = getattr(self, "_reports_task", None)
        if reports_task and not reports_task.done():
            reports_task.cancel()
            try:
                await reports_task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self._reports_task = None
        sampler = getattr(self, "_sys_sampler", None)
        flush_history = getattr(sampler, "flush_history", None)
        if callable(flush_history):
            try:
                flush_history()
            except Exception:  # noqa: BLE001 - 趋势落盘失败不影响插件停止
                pass
        self.store.flush()
        self.logger.info("监控已停止")

    @filter.event_message_type(filter.EventMessageType.ALL)
    async def on_any_message(self, event: AstrMessageEvent) -> None:
        """记录最近消息时间（心跳兜底）与关注群消息时间。不打断消息处理（无 yield）。"""
        try:
            pid = str(event.get_platform_id() or "")
        except Exception:  # noqa: BLE001
            pid = ""
        if pid:
            # 多目标：消息按所属平台实例分别记到对应探活器（非 OneBot 平台主要靠它兜底）。
            for target in getattr(self, "_targets", []):
                probe_obj = (
                    self.probe
                    if target == self._primary_target
                    else self._extra_probes.get(target)
                )
                note = getattr(probe_obj, "note_message", None)
                if not callable(note):
                    continue
                try:
                    if pid == self._resolve_platform_id(target):
                        note()
                except Exception:  # noqa: BLE001 - 单个目标异常不影响其它目标
                    continue
        try:
            get_group_id = getattr(event, "get_group_id", None)
            gid = str(get_group_id() if callable(get_group_id) else "") or ""
            if gid:
                self._group_last_msg[gid] = time.time()
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------
    # 命令（FR-6.3）
    # ------------------------------------------------------------------
    def _check_admin(self, event: AstrMessageEvent) -> bool:
        if not bool(self._cfg("admins_only", True)):
            return True
        try:
            return event.is_admin()
        except Exception:  # noqa: BLE001
            return False

    async def _probe_once(
        self, target_label: str
    ) -> tuple[WatchStateMachine, PlatformProbe, bool, str, str, float] | None:
        """对指定目标执行一次纯诊断探活；目标不存在返回 None。"""
        if target_label == self._primary_target:
            sm_obj, probe_obj = self.sm, self.probe
        else:
            sm_obj = self._extra_sms.get(target_label)
            probe_obj = self._extra_probes.get(target_label)
            if sm_obj is None or probe_obj is None:
                return None
        probe_obj.platform_id = self._resolve_platform_id(target_label)
        started = time.perf_counter()
        try:
            result = await probe_obj.probe()
            ok = bool(result.ok)
            method = result.method
            reason = (result.reason or "").strip() or "—"
        except Exception as exc:  # noqa: BLE001 - 探测异常也要给出可读输出
            ok, method = False, "none"
            reason = f"{type(exc).__name__}: {exc}"
        return sm_obj, probe_obj, ok, method, reason, time.perf_counter() - started

    @filter.command("wd_status", alias=COMMAND_ALIASES["wd_status"])
    async def cmd_status(self, event: AstrMessageEvent) -> AsyncGenerator[Any, None]:
        """查看被监控端状态、渠道健康度与最近告警。"""
        if not self._check_admin(event):
            yield event.plain_result(t("cmd_admin_only", await self._locale(event)))
            return
        locale = await self._locale(event)
        s = self.sm.snapshot
        ch_text = self._channels_health_text()
        last_probe = (
            datetime.fromtimestamp(s.last_probe_ts).strftime("%H:%M:%S")
            if s.last_probe_ts
            else "—"
        )
        last_alert = (
            datetime.fromtimestamp(s.last_alert_ts).strftime("%H:%M:%S")
            if s.last_alert_ts
            else "—"
        )
        muted = (
            datetime.fromtimestamp(s.muted_until).strftime("%H:%M:%S")
            if s.muted_until > time.time()
            else "—"
        )
        bucket = self._stats_bucket()
        raw_days = bucket.get("days")
        days = raw_days if isinstance(raw_days, dict) else {}
        today_raw = days.get(_day_key(time.time())) if isinstance(days, dict) else None
        today = today_raw if isinstance(today_raw, dict) else None
        today_offline = (
            int(today.get("offline_count", 0)) if isinstance(today, dict) else 0
        )
        today_offline_time = (
            format_duration(float(today.get("offline_seconds", 0.0) or 0.0), locale)
            if isinstance(today, dict) and today_offline
            else "—"
        )
        undelivered = len(self.store.pending_undelivered())
        targets_text = ", ".join(
            [f"{self._primary_target}={self.sm.state.value}"]
            + [f"{t}={s_obj.state.value}" for t, s_obj in self._extra_sms.items()]
        )
        yield event.plain_result(
            t(
                "cmd_status",
                locale,
                enabled=self._cfg("enabled", True),
                target=self.probe.platform_id,
                state=self.sm.state.value,
                targets=targets_text,
                fail=s.fail_streak,
                ok=s.ok_streak,
                last_probe=last_probe,
                last_alert=last_alert,
                today_offline=today_offline,
                today_offline_time=today_offline_time,
                undelivered=undelivered,
                muted_until=muted,
                channels=ch_text,
                fp=self._fingerprint_short() + ("…" if self._secret_fp else ""),
            )
        )

    @filter.command("wd_probe", alias=COMMAND_ALIASES["wd_probe"])
    async def cmd_probe(
        self, event: AstrMessageEvent, target: str = ""
    ) -> AsyncGenerator[Any, None]:
        """立即对指定（默认主目标）目标执行一次真实探活并输出结果。

        纯诊断命令：不推进状态机、不写盘、不触发告警，避免手动探测
        干扰后台周期的连续失败计数或误触发掉线通知。
        """
        if not self._check_admin(event):
            yield event.plain_result(t("cmd_admin_only", await self._locale(event)))
            return
        locale = await self._locale(event)
        name = (target or "").strip()
        target_label = (
            name if name and name != self._primary_target else self._primary_target
        )
        probed = await self._probe_once(target_label)
        if probed is None:
            yield event.plain_result(
                t(
                    "cmd_probe_unknown_target",
                    locale,
                    target=name,
                    targets=", ".join(self._targets) or "none",
                )
            )
            return
        sm_obj, probe_obj, ok, method, reason, elapsed = probed
        s = sm_obj.snapshot
        yield event.plain_result(
            t(
                "cmd_probe",
                locale,
                result=t("cmd_probe_ok" if ok else "cmd_probe_fail", locale),
                method=probe_method_label(method, locale),
                elapsed=f"{elapsed:.2f}",
                reason=reason,
                state=sm_obj.state.value,
                fail=s.fail_streak,
                ok=s.ok_streak,
                target=probe_obj.platform_id,
                channels=self._channels_health_text(),
                note=t("cmd_probe_note", locale),
            )
        )

    @filter.command("wd_bind", alias=COMMAND_ALIASES["wd_bind"])
    async def cmd_bind(
        self, event: AstrMessageEvent, channel: str = ""
    ) -> AsyncGenerator[Any, None]:
        """把当前会话 UMO 绑定为某渠道的告警目标。"""
        if not self._check_admin(event):
            yield event.plain_result(t("cmd_admin_only", await self._locale(event)))
            return
        channel = (channel or "").strip()
        if not channel:
            yield event.plain_result(t("cmd_usage_bind", await self._locale(event)))
            return
        ch_cfg = self._channels_cfg()
        if channel not in ch_cfg:
            yield event.plain_result(
                t(
                    "cmd_bind_unknown",
                    await self._locale(event),
                    channel=channel,
                    channels=", ".join(ch_cfg.keys()) or "none",
                )
            )
            return
        umo = event.unified_msg_origin
        self._bindings[channel] = umo
        self._binding_meta[channel] = {
            "unique_session": self._unique_session_enabled(umo),
            "ts": time.time(),
        }
        await self._save_bindings()
        # 同步保留一份到 state.json：兼容未启用 KV 的环境与旧版读取路径。
        self.store.set_binding(channel, umo)
        # 写回 umo：新配置(扁平)写 platform_umo；旧配置(嵌套)写 channels[channel].umo。
        try:
            flat_keys = (
                "email_enable",
                "webhook_enable",
                "platform_enable",
                "wecom_enable",
                "dingtalk_enable",
                "bark_enable",
                "serverchan_enable",
                "telegram_enable",
            )
            if any(k in self.config for k in flat_keys):
                if channel in ("qq_official", "webchat"):
                    self._set_cfg("platform_umo", umo)
                    # 若当前选中的平台渠道不是本次绑定的，切换过去。
                    if str(self._cfg("platform_channel", "webchat")) != channel:
                        self._set_cfg("platform_channel", channel)
            else:
                sub = ch_cfg.get(channel, {})
                if isinstance(sub, dict) and "umo" in sub:
                    sub["umo"] = umo
                    self._set_cfg("channels", ch_cfg)
        except Exception as exc:  # noqa: BLE001
            self.logger.warning("写回 umo 到配置失败: %s", exc)
        yield event.plain_result(
            t("cmd_bind_ok", await self._locale(event), channel=channel)
        )

    @filter.command("wd_test", alias=COMMAND_ALIASES["wd_test"])
    async def cmd_test(
        self, event: AstrMessageEvent, channel: str = ""
    ) -> AsyncGenerator[Any, None]:
        """向指定渠道（或全部）发送测试告警。"""
        if not self._check_admin(event):
            yield event.plain_result(t("cmd_admin_only", await self._locale(event)))
            return
        # 渠道名归一化：platform 别名、中文名与旧的具体平台名都接受。
        channel = normalize_channel_name(channel)

        notifiers = self._build_notifiers(channel or None)
        if not notifiers:
            # 给出可操作的失败原因，而不是笼统的"无渠道"。
            warnings = self._channels_config_warnings()
            hint = (
                ("；".join(warnings)) if warnings else "请先在配置里启用渠道并填好参数"
            )
            yield event.plain_result(
                t("cmd_test_no_channel", await self._locale(event)) + "（" + hint + "）"
            )
            return
        yield event.plain_result(
            t(
                "cmd_test_start",
                await self._locale(event),
                channels=", ".join(n.name for n in notifiers),
            )
        )
        title, body = await self._render_alert("test", umo=event.unified_msg_origin)
        result = await dispatch(
            notifiers,
            title,
            body,
            mode=str(self._cfg("dispatch_mode", "sequential")),
            retries=int(self._cfg("channel_retries", 2)),
        )
        if result.ok:
            msg = t(
                "delivered_by",
                await self._locale(event),
                channels=", ".join(result.delivered),
            )
        else:
            msg = t("all_channels_failed", await self._locale(event))
        yield event.plain_result(
            t("cmd_test_result", await self._locale(event), result=msg)
        )

    def _apply_mute(self, minutes: int) -> None:
        """对所有监控目标统一设置/取消临时静默并持久化。"""
        for tgt in self._targets:
            sm_obj = self.sm if tgt == self._primary_target else self._extra_sms[tgt]
            if minutes == 0:
                sm_obj.unmute()
            else:
                sm_obj.mute_for(minutes)
            self._persist_target_state(tgt, sm_obj)

    @filter.command("wd_mute", alias=COMMAND_ALIASES["wd_mute"])
    async def cmd_mute(
        self, event: AstrMessageEvent, minutes: int = 0
    ) -> AsyncGenerator[Any, None]:
        """临时静默 N 分钟（0 表示取消静默）。"""
        if not self._check_admin(event):
            yield event.plain_result(t("cmd_admin_only", await self._locale(event)))
            return
        if minutes < 0:
            yield event.plain_result(t("cmd_mute_bad", await self._locale(event)))
            return
        self._apply_mute(minutes)
        yield event.plain_result(
            t("cmd_mute_ok", await self._locale(event), minutes=minutes)
            if minutes
            else "已取消静默。"
        )

    @filter.command("wd_code", alias=COMMAND_ALIASES["wd_code"])
    async def cmd_code(
        self, event: AstrMessageEvent, value: str = ""
    ) -> AsyncGenerator[Any, None]:
        """把用户输入的值按 MD5 与已存指纹比对；尚无指纹时记录摘要。

        只输出摘要前 8 位与匹配结论，绝不回显输入原值，也不把原值写入
        KV / state.json / 事件日志。MD5 仅作指纹，不参与授权码认证。
        """
        if not self._check_admin(event):
            yield event.plain_result(t("cmd_admin_only", await self._locale(event)))
            return
        locale = await self._locale(event)
        raw = (value or "").strip()
        if not raw:
            yield event.plain_result(t("cmd_code_usage", locale))
            return
        digest = md5_fingerprint(raw)
        short = digest[:8]
        if not self._secret_fp:
            # 首次使用：把用户输入按 MD5 存放（只存摘要）。
            self._secret_fp = digest
            await self._save_secret_fingerprint()
            yield event.plain_result(t("cmd_code_stored", locale, fp=short))
            return
        key = "cmd_code_match" if digest == self._secret_fp else "cmd_code_mismatch"
        yield event.plain_result(t(key, locale, fp=short, stored=self._secret_fp[:8]))

    @filter.command("wd_list", alias=COMMAND_ALIASES["wd_list"])
    async def cmd_list(self, event: AstrMessageEvent) -> AsyncGenerator[Any, None]:
        """列出当前已加载的平台实例（ID / 适配器类型），帮助填写 watch_target。"""
        if not self._check_admin(event):
            yield event.plain_result(t("cmd_admin_only", await self._locale(event)))
            return
        locale = await self._locale(event)
        mgr = getattr(self.context, "platform_manager", None)
        insts = list(getattr(mgr, "platform_insts", None) or [])
        rows: list[tuple[str, str]] = []
        for inst in insts:
            try:
                meta = inst.meta()
                rows.append((str(meta.id), str(meta.name)))
            except Exception:  # noqa: BLE001 - 单个实例异常不影响列举
                continue
        if not rows:
            yield event.plain_result(t("cmd_list_empty", locale))
            return
        resolved = self._resolve_platform_id(self._primary_target)
        lines = [
            t(
                "cmd_list_header",
                locale,
                target=self._primary_target,
                resolved=resolved,
            )
        ]
        for pid, name in rows:
            mark = t("cmd_list_current", locale) if pid == resolved else ""
            lines.append(t("cmd_list_line", locale, id=pid, name=name, mark=mark))
        yield event.plain_result("\n".join(lines))

    @filter.command("wd_history", alias=COMMAND_ALIASES["wd_history"])
    async def cmd_history(
        self, event: AstrMessageEvent, count: int = 10
    ) -> AsyncGenerator[Any, None]:
        """查看最近掉线/恢复事件（默认 10 条，最多 20 条，最新在前）。"""
        if not self._check_admin(event):
            yield event.plain_result(t("cmd_admin_only", await self._locale(event)))
            return
        locale = await self._locale(event)
        try:
            n = max(1, min(int(count or 10), 20))
        except (TypeError, ValueError):
            n = 10
        items = self._history_events(n)
        if not items:
            yield event.plain_result(t("cmd_history_empty", locale))
            return
        lines: list[str] = []
        for item in items:
            ts = float(item.get("ts", 0.0) or 0.0)
            when = datetime.fromtimestamp(ts).strftime("%m-%d %H:%M:%S") if ts else "—"
            state_raw = str(item.get("state", ""))
            state_label = t(f"state_{state_raw.lower()}", locale) or state_raw
            dur_raw = item.get("duration")
            extra = ""
            if isinstance(dur_raw, (int, float)) and dur_raw > 0:
                extra = t(
                    "cmd_history_duration",
                    locale,
                    duration=format_duration(dur_raw, locale),
                )
            lines.append(
                t(
                    "cmd_history_line",
                    locale,
                    time=when,
                    target=str(item.get("target") or self._primary_target),
                    state=state_label,
                    duration=extra,
                    method=probe_method_label(str(item.get("method", "")), locale),
                    reason=str(item.get("reason", "") or "—"),
                )
            )
        yield event.plain_result(
            t("cmd_history_header", locale, n=n) + "\n".join(lines)
        )

    @filter.command("wd_stats", alias=COMMAND_ALIASES["wd_stats"])
    async def cmd_stats(self, event: AstrMessageEvent) -> AsyncGenerator[Any, None]:
        """查看今日 / 近 7 天掉线统计（多目标时逐个目标列出）。"""
        if not self._check_admin(event):
            yield event.plain_result(t("cmd_admin_only", await self._locale(event)))
            return
        locale = await self._locale(event)
        now = time.time()
        targets = [self._primary_target, *self._extra_sms.keys()]
        multi = len(targets) > 1
        parts: list[str] = [t("cmd_stats_header", locale)]
        for idx, target in enumerate(targets):
            bucket = self._stats_bucket(target)
            raw_days = bucket.get("days")
            days = raw_days if isinstance(raw_days, dict) else {}
            today = _sum_days(days, [_day_key(now)])
            week = _sum_days(days, [_day_key(now - i * 86400) for i in range(7)])
            avg = (
                week["recover_sum_seconds"] / week["recover_count"]
                if week["recover_count"]
                else 0.0
            )
            if multi:
                parts.append(t("cmd_stats_target", locale, target=target))
            parts.append(
                t(
                    "cmd_stats_today",
                    locale,
                    offline=today["offline_count"],
                    offline_time=(
                        format_duration(today["offline_seconds"], locale)
                        if today["offline_seconds"] > 0
                        else "—"
                    ),
                )
            )
            parts.append(
                t(
                    "cmd_stats_week",
                    locale,
                    offline=week["offline_count"],
                    offline_time=(
                        format_duration(week["offline_seconds"], locale)
                        if week["offline_seconds"] > 0
                        else "—"
                    ),
                    max_offline=(
                        format_duration(week["max_offline_seconds"], locale)
                        if week["max_offline_seconds"] > 0
                        else "—"
                    ),
                    avg_recover=(
                        format_duration(avg, locale) if week["recover_count"] else "—"
                    ),
                )
            )
            parts.append(
                t(
                    "cmd_stats_last_offline",
                    locale,
                    ts=_fmt_ts(bucket.get("last_offline_ts")),
                )
            )
            parts.append(
                t(
                    "cmd_stats_last_recover",
                    locale,
                    ts=_fmt_ts(bucket.get("last_recover_ts")),
                )
            )
            if idx < len(targets) - 1:
                parts.append("\n")
        yield event.plain_result("".join(parts))

    @filter.command("wd_resend", alias=COMMAND_ALIASES["wd_resend"])
    async def cmd_resend(self, event: AstrMessageEvent) -> AsyncGenerator[Any, None]:
        """手动补发未送达告警队列。"""
        if not self._check_admin(event):
            yield event.plain_result(t("cmd_admin_only", await self._locale(event)))
            return
        locale = await self._locale(event)
        pending = self.store.pending_undelivered()
        if not pending:
            yield event.plain_result(t("cmd_resend_none", locale))
            return
        if not self._build_notifiers():
            yield event.plain_result(
                t("cmd_resend_no_channel", locale, pending=len(pending))
            )
            return
        res = await self._flush_undelivered(force=True)
        yield event.plain_result(
            t(
                "cmd_resend_result",
                locale,
                delivered=res["delivered"],
                failed=res["failed"],
                expired=res["expired"],
                pending=res["pending"],
            )
        )

    @filter.command("wd_ack", alias=COMMAND_ALIASES["wd_ack"])
    async def cmd_ack(
        self, event: AstrMessageEvent, target: str = ""
    ) -> AsyncGenerator[Any, None]:
        """确认已知悉离线告警（停止持续提醒与升级）；恢复后自动清除。"""
        if not self._check_admin(event):
            yield event.plain_result(t("cmd_admin_only", await self._locale(event)))
            return
        locale = await self._locale(event)
        name = (target or "").strip()
        if name and name != "all" and name not in self._targets:
            yield event.plain_result(
                t(
                    "cmd_probe_unknown_target",
                    locale,
                    target=name,
                    targets=", ".join(self._targets) or "none",
                )
            )
            return
        selected = list(self._targets) if (not name or name == "all") else [name]
        acked: list[str] = []
        for tgt in selected:
            sm_obj = self.sm if tgt == self._primary_target else self._extra_sms[tgt]
            if sm_obj.state == WatchState.OFFLINE:
                sm_obj.snapshot.acked = True
                self._persist_target_state(tgt, sm_obj)
                acked.append(tgt)
        if not acked:
            yield event.plain_result(t("cmd_ack_none", locale))
            return
        yield event.plain_result(t("cmd_ack_ok", locale, targets=", ".join(acked)))

    # ------------------------------------------------------------------
    # 告警按钮交互（@filter.button_action）
    # ------------------------------------------------------------------
    @staticmethod
    def _button_data(event: AstrMessageEvent) -> dict[str, Any]:
        """安全读取按钮回调携带的 data 字典。"""
        try:
            interaction = event.get_button_interaction()
        except Exception:  # noqa: BLE001
            interaction = None
        data = getattr(interaction, "data", None) if interaction is not None else None
        return data if isinstance(data, dict) else {}

    @filter.button_action("watchdog:ack")
    async def on_btn_ack(self, event: AstrMessageEvent) -> AsyncGenerator[Any, None]:
        """告警按钮「确认」：标记对应目标已确认，停止持续提醒/升级。"""
        locale = await self._locale(event)
        if not self._check_admin(event):
            yield event.plain_result(t("cmd_admin_only", locale))
            return
        data = self._button_data(event)
        target = str(data.get("target", "") or "")
        if target not in self._targets:
            target = self._primary_target
        sm_obj = self.sm if target == self._primary_target else self._extra_sms[target]
        sm_obj.snapshot.acked = True
        self._persist_target_state(target, sm_obj)
        yield event.plain_result(t("btn_ack_done", locale, target=target))

    @filter.button_action("watchdog:probe")
    async def on_btn_probe(self, event: AstrMessageEvent) -> AsyncGenerator[Any, None]:
        """告警按钮「立即探测」：对对应目标跑一次只读探测并回报结果。"""
        locale = await self._locale(event)
        data = self._button_data(event)
        target = str(data.get("target", "") or "")
        if target not in self._targets:
            target = self._primary_target
        probed = await self._probe_once(target)
        if probed is None:
            yield event.plain_result(t("btn_none", locale))
            return
        _sm, probe_obj, ok, method, reason, elapsed = probed
        yield event.plain_result(
            t(
                "btn_probe_done",
                locale,
                target=probe_obj.platform_id or target,
                result=t("cmd_probe_ok" if ok else "cmd_probe_fail", locale),
                elapsed=f"{elapsed:.2f}",
                reason=reason,
            )
        )

    @filter.button_action("watchdog:mute60")
    async def on_btn_mute60(self, event: AstrMessageEvent) -> AsyncGenerator[Any, None]:
        """告警按钮「静默1小时」：所有目标静默 60 分钟。"""
        locale = await self._locale(event)
        if not self._check_admin(event):
            yield event.plain_result(t("cmd_admin_only", locale))
            return
        self._apply_mute(60)
        yield event.plain_result(t("btn_mute_done", locale))

    # ------------------------------------------------------------------
    # 插件可视化视图（views/status）后端数据
    # ------------------------------------------------------------------
    @filter.command("wd_report", alias=COMMAND_ALIASES["wd_report"])
    async def cmd_report(
        self, event: AstrMessageEvent, days: int = 7
    ) -> AsyncGenerator[Any, None]:
        """查看近 N 天可用率报告（MTTR / MTBF / 最差一天），默认 7 天。"""
        if not self._check_admin(event):
            yield event.plain_result(t("cmd_admin_only", await self._locale(event)))
            return
        locale = await self._locale(event)
        try:
            n = max(1, min(int(days or 7), 90))
        except (TypeError, ValueError):
            yield event.plain_result(t("cmd_report_period_bad", locale))
            return
        now = time.time()
        keys = [_day_key(now - i * 86400) for i in range(n)]
        period = float(n * 86400)
        parts: list[str] = [t("cmd_report_header", locale, days=n)]
        for tgt in self._targets:
            bucket = self._stats_bucket(tgt)
            raw_bucket_days = bucket.get("days")
            bucket_days = raw_bucket_days if isinstance(raw_bucket_days, dict) else {}
            total = _sum_days(bucket_days, keys)
            offline_sec = float(total["offline_seconds"])
            uptime = max(0.0, 100.0 * (1.0 - offline_sec / period)) if period else 0.0
            count = int(total["offline_count"])
            mttr = (
                total["recover_sum_seconds"] / total["recover_count"]
                if total["recover_count"]
                else 0.0
            )
            mtbf = ((period - offline_sec) / count) if count else 0.0
            worst_key = ""
            worst_sec = 0.0
            for key in keys:
                day = bucket_days.get(key)
                if isinstance(day, dict):
                    sec = float(day.get("offline_seconds", 0.0) or 0.0)
                    if sec > worst_sec:
                        worst_sec = sec
                        worst_key = key
            if worst_key:
                raw_worst = bucket_days.get(worst_key)
                worst_day = raw_worst if isinstance(raw_worst, dict) else {}
                worst_text = t(
                    "cmd_report_worst_day",
                    locale,
                    date=worst_key,
                    offline=int(worst_day.get("offline_count", 0) or 0),
                    duration=format_duration(worst_sec, locale),
                )
            else:
                worst_text = "—"
            parts.append(t("cmd_stats_target", locale, target=tgt))
            parts.append(
                t(
                    "cmd_report_uptime",
                    locale,
                    uptime=f"{uptime:.2f}",
                    offline_time=(
                        format_duration(offline_sec, locale) if offline_sec > 0 else "—"
                    ),
                    days=n,
                )
            )
            parts.append(
                t(
                    "cmd_report_outage",
                    locale,
                    offline=count,
                    mttr=format_duration(mttr, locale) if mttr > 0 else "—",
                    mtbf=format_duration(mtbf, locale) if mtbf > 0 else "—",
                    max_offline=(
                        format_duration(total["max_offline_seconds"], locale)
                        if total["max_offline_seconds"] > 0
                        else "—"
                    ),
                )
            )
            parts.append(t("cmd_report_worst", locale, worst=worst_text))
        yield event.plain_result("".join(parts))

    @filter.command("wd_diag", alias=COMMAND_ALIASES["wd_diag"])
    async def cmd_diag(self, event: AstrMessageEvent) -> AsyncGenerator[Any, None]:
        """输出已脱敏诊断包：实例解析、状态、渠道健康、熔断、未送达、最近事件。"""
        if not self._check_admin(event):
            yield event.plain_result(t("cmd_admin_only", await self._locale(event)))
            return
        locale = await self._locale(event)
        lines = [t("cmd_diag_header", locale)]
        for tgt in self._targets:
            sm_obj = self.sm if tgt == self._primary_target else self._extra_sms[tgt]
            probe_obj = (
                self.probe
                if tgt == self._primary_target
                else self._extra_probes.get(tgt)
            )
            snap = sm_obj.snapshot
            lines.append(
                t(
                    "cmd_diag_target",
                    locale,
                    target=tgt,
                    resolved=getattr(probe_obj, "platform_id", "—") or "—",
                    state=sm_obj.state.value,
                    fail=snap.fail_streak,
                    ok=snap.ok_streak,
                    last_probe=_fmt_ts(snap.last_probe_ts),
                    acked=str(bool(snap.acked)).lower(),
                    escalated=str(bool(snap.escalated)).lower(),
                    reason=(snap.last_error or "—")[:120],
                )
            )
        warnings = self._channels_config_warnings()
        chan_text = ", ".join(n.name for n in self._build_notifiers()) or "none"
        if warnings:
            chan_text += " ⚠️" + "；".join(warnings)
        lines.append(t("cmd_diag_channels", locale, channels=chan_text))
        breaker = self._breaker.snapshot()
        if breaker:
            breaker_text = "; ".join(
                f"{name}: fail={int(st.get('failures', 0))} "
                f"open_until={_fmt_ts(st.get('open_until', 0))}"
                for name, st in breaker.items()
            )
        else:
            breaker_text = "—"
        lines.append(t("cmd_diag_breaker", locale, breaker=breaker_text))
        pending = self.store.pending_undelivered()
        lines.append(t("cmd_diag_undelivered", locale, n=len(pending)))
        events = self._history_events(5)
        if events:
            ev_lines = [
                t(
                    "cmd_history_line",
                    locale,
                    time=_fmt_ts(item.get("ts", 0)),
                    target=str(item.get("target") or self._primary_target),
                    state=str(item.get("state", "")),
                    duration="",
                    method=probe_method_label(str(item.get("method", "")), locale),
                    reason=str(item.get("reason", "") or "—"),
                )
                for item in events
            ]
            ev_text = "\n".join(ev_lines)
        else:
            ev_text = t("cmd_diag_no_events", locale)
        lines.append(t("cmd_diag_events", locale, events=ev_text))
        yield event.plain_result("".join(lines))

    def _config_check_issues(self, locale: str = "zh-CN") -> list[str]:
        """配置自检：返回人可读问题列表（空列表=通过）。"""
        issues: list[str] = []
        mgr = getattr(self.context, "platform_manager", None)
        insts = list(getattr(mgr, "platform_insts", None) or [])
        ids: set[str] = set()
        names: set[str] = set()
        for inst in insts:
            try:
                meta = inst.meta()
                ids.add(str(meta.id))
                names.add(str(meta.name))
            except Exception:  # noqa: BLE001
                continue
        for target in self._platform_targets:
            if target not in ids and target not in names:
                issues.append(t("chk_target_unresolved", locale, target=target))
        for err in self._service_config_errors:
            issues.append(t("chk_service_bad", locale, detail=err))
        warnings = self._channels_config_warnings()
        for w in warnings:
            issues.append(t("chk_channel", locale, detail=w))
        if not warnings:
            try:
                has_channel = bool(self._build_notifiers())
            except Exception:  # noqa: BLE001
                has_channel = False
            if not has_channel:
                issues.append(t("chk_no_channel", locale))
        template_fields = (
            ("alert_template", ALERT_FIELDS),
            ("recover_template", ALERT_FIELDS),
            ("repeat_template", ALERT_FIELDS),
            ("escalate_template", ALERT_FIELDS),
            ("flap_template", ALERT_FIELDS),
            ("aggregate_template", AGGREGATE_FIELDS),
        )
        for field, allowed in template_fields:
            value = str(self._cfg(field, "") or "")
            unknown = unknown_template_fields(value, allowed)
            if unknown:
                issues.append(
                    t(
                        "chk_template_unknown",
                        locale,
                        field=field,
                        names=", ".join(unknown),
                    )
                )
        _stages, stage_errors = self._parse_escalate_stages()
        for err in stage_errors:
            issues.append(t("chk_escalate_bad", locale, detail=err))
        daily_time = str(self._cfg("daily_summary_time", "08:00") or "")
        if daily_time and _parse_hhmm(daily_time) is None:
            issues.append(t("chk_daily_time_bad", locale, value=daily_time))
        weekly_time = str(self._cfg("weekly_summary_time", "09:00") or "")
        if weekly_time and _parse_hhmm(weekly_time) is None:
            issues.append(t("chk_weekly_time_bad", locale, value=weekly_time))
        usage_daily_time = str(self._cfg("usage_daily_time", "09:00") or "")
        if usage_daily_time and _parse_hhmm(usage_daily_time) is None:
            issues.append(t("chk_usage_daily_time_bad", locale, value=usage_daily_time))
        usage_weekly_time = str(self._cfg("usage_weekly_time", "09:00") or "")
        if usage_weekly_time and _parse_hhmm(usage_weekly_time) is None:
            issues.append(
                t("chk_usage_weekly_time_bad", locale, value=usage_weekly_time)
            )
        quiet_bad = _quiet_config_error(self._cfg("quiet_hours", ""))
        if quiet_bad:
            issues.append(t("chk_quiet_bad", locale, value=quiet_bad))
        maintenance_bad = _maintenance_config_error(
            self._cfg("maintenance_windows", "")
        )
        if maintenance_bad:
            issues.append(t("chk_maintenance_bad", locale, value=maintenance_bad))
        raw_custom = self._cfg("balance_custom", [])
        if isinstance(raw_custom, str):
            custom_entries = [raw_custom] if raw_custom.strip() else []
        elif isinstance(raw_custom, (list, tuple)):
            custom_entries = [str(x) for x in raw_custom]
        else:
            custom_entries = []
        if custom_entries:
            _queries, _unsupported, balance_errors = build_balance_queries(
                self._balance_provider_dicts(), custom_entries
            )
            for err in balance_errors:
                issues.append(t("chk_balance_bad", locale, detail=err))
        issues.extend(self._qq_official_check_issues(locale, insts))
        return issues

    def _qq_official_check_issues(self, locale: str, insts: list[Any]) -> list[str]:
        """QQ 官方平台会话渠道检查：UMO 绑定与群会话 scene/msg_id 缓存。"""
        if not bool(self._cfg("platform_enable", False)):
            return []
        channel = str(self._cfg("platform_channel", "webchat") or "webchat")
        if channel != "qq_official":
            return []
        issues: list[str] = []
        bindings = self._bindings or self.store.get_bindings()
        umo = (
            str(self._cfg("platform_umo", "") or "").strip()
            or str(bindings.get("qq_official", "") or "").strip()
        )
        if not umo:
            issues.append(t("chk_qq_no_umo", locale))
            return issues
        parts = umo.split(":", 2)
        if len(parts) != 3 or not parts[0] or not parts[1] or not parts[2]:
            issues.append(t("chk_qq_umo_bad", locale, umo=umo))
            return issues
        platform_id, msg_type, raw_sid = parts
        inst: Any = None
        for candidate in insts:
            try:
                meta = candidate.meta()
                if str(meta.id) == platform_id:
                    inst = candidate
                    break
            except Exception:  # noqa: BLE001
                continue
        if inst is None:
            issues.append(t("chk_qq_instance_missing", locale, platform=platform_id))
            return issues
        if "group" not in msg_type.lower():
            # 私聊（FriendMessage / C2C）可直接主动推送，无需缓存。
            return issues
        # 与适配器 _send_by_session_common 一致：群会话 id 取 "_" 后段。
        sid = raw_sid.rsplit("_", 1)[-1]
        scene_map = getattr(inst, "_session_scene", None)
        scene = scene_map.get(sid) if isinstance(scene_map, dict) else None
        msg_map = getattr(inst, "_session_last_message_id", None)
        has_msg_id = bool(
            isinstance(msg_map, dict) and str(msg_map.get(sid, "") or "").strip()
        )
        allow = bool(getattr(inst, "_allow_group_proactive_send", False))
        if scene == "group" and allow:
            # 当前适配器在 scene=="group" 且允许群主动推送时不要求 msg_id。
            return issues
        issues.append(
            t(
                "chk_qq_group_scene",
                locale,
                umo=umo,
                scene=scene or "—",
                has_msg_id=t("chk_yes" if has_msg_id else "chk_no", locale),
            )
        )
        return issues

    @filter.command("wd_check", alias=COMMAND_ALIASES["wd_check"])
    async def cmd_check(self, event: AstrMessageEvent) -> AsyncGenerator[Any, None]:
        """配置自检：目标解析、渠道必填、模板占位符、升级链/静默/摘要格式、QQ 官方群会话缓存。"""
        if not self._check_admin(event):
            yield event.plain_result(t("cmd_admin_only", await self._locale(event)))
            return
        locale = await self._locale(event)
        issues = self._config_check_issues(locale)
        if not issues:
            yield event.plain_result(t("cmd_check_ok", locale))
            return
        header = t("cmd_check_header", locale, n=len(issues))
        body = "\n".join(f"- {item}" for item in issues)
        yield event.plain_result(header + body)

    def _export_payload(self) -> dict[str, Any]:
        """构造脱敏导出内容：状态、统计、事件、未送达摘要与非敏感设置。"""
        now = time.time()
        targets_snapshot: dict[str, Any] = {}
        for tgt in self._targets:
            sm_obj = self.sm if tgt == self._primary_target else self._extra_sms[tgt]
            targets_snapshot[tgt] = sm_obj.snapshot.to_dict()
        data = self.store.load()
        raw_events = data.get("events")
        events = raw_events if isinstance(raw_events, list) else []
        pending = self.store.pending_undelivered()
        settings = {
            "enabled": bool(self._cfg("enabled", True)),
            "probe_interval": _safe_int(self._cfg("probe_interval", 10), 10),
            "offline_threshold": _safe_int(self._cfg("offline_threshold", 3), 3),
            "online_threshold": _safe_int(self._cfg("online_threshold", 2), 2),
            "alert_cooldown": _safe_int(self._cfg("alert_cooldown", 600), 600),
            "watch_target": str(self._cfg("watch_target", "aiocqhttp")),
            "watch_targets": list(self._platform_targets),
            "service_targets": [f"{sp.label}:{sp.kind}" for sp in self._service_specs],
            "dispatch_mode": str(self._cfg("dispatch_mode", "sequential")),
            "channel_order": list(self._cfg("channel_order", []) or []),
            "repeat_alert_interval": _safe_int(
                self._cfg("repeat_alert_interval", 0), 0
            ),
            "escalate_after": _safe_int(self._cfg("escalate_after", 0), 0),
            "escalate_stages": list(self._cfg("escalate_stages", []) or []),
            "aggregate_alerts": bool(self._cfg("aggregate_alerts", True)),
            "flap_window": _safe_int(self._cfg("flap_window", 0), 0),
            "flap_hits": _safe_int(self._cfg("flap_hits", 3), 3),
            "daily_summary_enable": bool(self._cfg("daily_summary_enable", False)),
            "daily_summary_time": str(self._cfg("daily_summary_time", "08:00")),
            "weekly_summary_enable": bool(self._cfg("weekly_summary_enable", False)),
            "weekly_summary_weekday": str(
                self._cfg("weekly_summary_weekday", "mon") or "mon"
            ),
            "weekly_summary_time": str(self._cfg("weekly_summary_time", "09:00")),
            "usage_enable": bool(self._cfg("usage_enable", True)),
            "usage_daily_enable": bool(self._cfg("usage_daily_enable", False)),
            "usage_daily_time": str(self._cfg("usage_daily_time", "09:00")),
            "usage_weekly_enable": bool(self._cfg("usage_weekly_enable", False)),
            "usage_weekly_weekday": str(
                self._cfg("usage_weekly_weekday", "mon") or "mon"
            ),
            "usage_weekly_time": str(self._cfg("usage_weekly_time", "09:00")),
            "quiet_hours": str(self._cfg("quiet_hours", "")),
            "maintenance_windows": str(self._cfg("maintenance_windows", "")),
            "connectivity_check_enable": bool(
                self._cfg("connectivity_check_enable", True)
            ),
            "webhook_sign_enable": bool(self._cfg("webhook_sign_enable", False)),
        }
        return {
            "exported_at": now,
            "exported_at_text": datetime.fromtimestamp(now).strftime(
                "%Y-%m-%d %H:%M:%S"
            ),
            "settings": settings,
            "targets": targets_snapshot,
            "stats": self.store.get_stats(),
            "events": events[-50:],
            "undelivered": [
                {
                    "event": item.get("event"),
                    "target": item.get("target"),
                    "ts": item.get("ts"),
                    "attempts": item.get("attempts", 0),
                }
                for item in pending
                if isinstance(item, dict)
            ],
        }

    @filter.command("wd_export", alias=COMMAND_ALIASES["wd_export"])
    async def cmd_export(self, event: AstrMessageEvent) -> AsyncGenerator[Any, None]:
        """导出脱敏状态/统计/事件备份到数据目录 exports/ 下。"""
        if not self._check_admin(event):
            yield event.plain_result(t("cmd_admin_only", await self._locale(event)))
            return
        locale = await self._locale(event)
        try:
            payload = self._export_payload()
            name = (
                "watchdog-export-" + datetime.now().strftime("%Y%m%d-%H%M%S") + ".json"
            )
            out_dir = self.store.data_dir / "exports"
            out_dir.mkdir(parents=True, exist_ok=True)
            path = out_dir / name
            path.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            size = path.stat().st_size
            events_n = len(payload.get("events") or [])
            targets_n = len(payload.get("targets") or {})
        except Exception as exc:  # noqa: BLE001
            yield event.plain_result(
                t(
                    "cmd_export_fail",
                    locale,
                    reason=f"{type(exc).__name__}: {exc}",
                )
            )
            return
        yield event.plain_result(
            t(
                "cmd_export_ok",
                locale,
                path=str(path),
                size=size,
                targets=targets_n,
                events=events_n,
            )
        )

    @filter.command("wd_on", alias=COMMAND_ALIASES["wd_on"])
    async def cmd_on(self, event: AstrMessageEvent) -> AsyncGenerator[Any, None]:
        """启用监控。"""
        if not self._check_admin(event):
            yield event.plain_result(t("cmd_admin_only", await self._locale(event)))
            return
        self._set_cfg("enabled", True)
        yield event.plain_result(t("cmd_on_ok", await self._locale(event)))

    @filter.command("wd_off", alias=COMMAND_ALIASES["wd_off"])
    async def cmd_off(self, event: AstrMessageEvent) -> AsyncGenerator[Any, None]:
        """停用监控。"""
        if not self._check_admin(event):
            yield event.plain_result(t("cmd_admin_only", await self._locale(event)))
            return
        self._set_cfg("enabled", False)
        yield event.plain_result(t("cmd_off_ok", await self._locale(event)))

    @filter.command("wd_help", alias=COMMAND_ALIASES["wd_help"])
    async def cmd_help(self, event: AstrMessageEvent) -> AsyncGenerator[Any, None]:
        """列出命令。"""
        yield event.plain_result(t("cmd_help", await self._locale(event)))

    @filter.command("wd_sys", alias=COMMAND_ALIASES["wd_sys"])
    async def cmd_sys(self, event: AstrMessageEvent) -> AsyncGenerator[Any, None]:
        """查看服务器与插件进程资源占用（CPU/内存/磁盘/进程/网络）。"""
        if not self._check_admin(event):
            yield event.plain_result(t("cmd_admin_only", await self._locale(event)))
            return
        locale = await self._locale(event)
        snap = self._system_snapshot()
        if not snap.get("available"):
            yield event.plain_result(
                t(
                    "cmd_sys_unavailable",
                    locale,
                    reason=str(snap.get("reason") or "—"),
                )
            )
            return
        cpu = snap.get("cpu") or {}
        mem = snap.get("memory") or {}
        disk = snap.get("disk")
        proc = snap.get("process") or {}
        system = snap.get("system") or {}
        net = snap.get("net") or {}
        plugin = snap.get("plugin") or {}
        load = cpu.get("load_avg")
        load_text = (
            t("cmd_sys_load", locale, l1=load[0], l5=load[1], l15=load[2])
            if isinstance(load, (list, tuple)) and len(load) == 3
            else ""
        )
        rss = proc.get("rss_bytes") or 0
        total_mem = mem.get("total_bytes") or 0
        mem_percent = round(rss / total_mem * 100, 1) if rss and total_mem else 0.0
        sent_rate = net.get("sent_rate_bps")
        recv_rate = net.get("recv_rate_bps")
        parts = [
            t("cmd_sys_header", locale),
            t(
                "cmd_sys_host",
                locale,
                hostname=system.get("hostname") or "—",
                platform=system.get("platform") or "—",
                uptime=format_duration(system.get("uptime_seconds") or 0, locale),
            ),
            t(
                "cmd_sys_cpu",
                locale,
                percent=cpu.get("percent") or 0.0,
                count=int(cpu.get("count") or 0),
                load=load_text,
            ),
            t(
                "cmd_sys_mem",
                locale,
                used=format_bytes(mem.get("used_bytes")),
                total=format_bytes(total_mem),
                percent=mem.get("percent") or 0.0,
            ),
        ]
        if isinstance(disk, dict):
            parts.append(
                t(
                    "cmd_sys_disk",
                    locale,
                    used=format_bytes(disk.get("used_bytes")),
                    total=format_bytes(disk.get("total_bytes")),
                    percent=disk.get("percent") or 0.0,
                )
            )
        else:
            parts.append(t("cmd_sys_disk_na", locale))
        parts.extend(
            [
                t(
                    "cmd_sys_net",
                    locale,
                    sent_rate=(
                        format_bytes(sent_rate, per_second=True)
                        if sent_rate is not None
                        else "—"
                    ),
                    recv_rate=(
                        format_bytes(recv_rate, per_second=True)
                        if recv_rate is not None
                        else "—"
                    ),
                    sent_total=format_bytes(net.get("sent_bytes")),
                    recv_total=format_bytes(net.get("recv_bytes")),
                ),
                t(
                    "cmd_sys_proc",
                    locale,
                    pid=int(proc.get("pid") or 0),
                    cpu=proc.get("cpu_percent") or 0.0,
                    rss=format_bytes(rss),
                    mem_percent=mem_percent,
                    threads=int(proc.get("threads") or 0),
                    uptime=format_duration(proc.get("uptime_seconds") or 0, locale),
                ),
                t(
                    "cmd_sys_data",
                    locale,
                    size=format_bytes(plugin.get("data_bytes")),
                ),
            ]
        )
        yield event.plain_result("".join(parts))

    @filter.command("wd_balance", alias=COMMAND_ALIASES["wd_balance"])
    async def cmd_balance(self, event: AstrMessageEvent) -> AsyncGenerator[Any, None]:
        """查询 AstrBot 已配置模型提供商的账户余额。"""
        if not self._check_admin(event):
            yield event.plain_result(t("cmd_admin_only", await self._locale(event)))
            return
        locale = await self._locale(event)
        payload = await self._refresh_balance(force=True)
        yield event.plain_result(self._format_balance_text(payload, locale))

    @filter.command("wd_usage", alias=COMMAND_ALIASES["wd_usage"])
    async def cmd_usage(
        self, event: AstrMessageEvent, period: str = ""
    ) -> AsyncGenerator[Any, None]:
        """查看 AstrBot 的 Token 用量明细（today / yesterday / 7d）。"""
        if not self._check_admin(event):
            yield event.plain_result(t("cmd_admin_only", await self._locale(event)))
            return
        locale = await self._locale(event)
        payload = await self._refresh_usage(force=True)
        yield event.plain_result(self._format_usage_text(payload, locale, period))

    # ------------------------------------------------------------------
    async def _locale(self, event: AstrMessageEvent) -> str:
        """按会话实际生效的语言返回命令回复语言（失败回退 zh-CN）。"""
        try:
            get_locale = getattr(self.context, "get_locale", None)
            if callable(get_locale):
                locale = await get_locale(event.unified_msg_origin)
                if locale:
                    return str(locale)
        except Exception:  # noqa: BLE001
            pass
        return "zh-CN"


# 框架按模块中的 Star 子类自动注册，无需显式 register。
