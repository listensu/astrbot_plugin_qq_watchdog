"""AstrBot QQ 看门狗插件（M1 MVP）。

在被监控端（默认 QQ aiocqhttp / OneBot v11）掉线、恢复时，
按配置通过邮件 / 平台会话 / Webhook 等多渠道发出告警，全程可配置、可手动验证、
可追溯。详见 README.md。

架构（§6.1）::

    周期探活(probe) -> 状态机(WatchStateMachine) -> 模板渲染 -> 分发(dispatch)
         -> 落盘(WatchStore) + 日志
    命令 /wd_* -> 绑定 UMO / 手动测试 / 静默 / 开关
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from astrbot.api import AstrBotConfig
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star, StarTools

from .dispatcher import ChannelBreaker, dispatch
from .group_watch import GroupEventWatcher
from .i18n import (
    AGGREGATE_FIELDS,
    ALERT_FIELDS,
    format_duration,
    probe_method_label,
    t,
    unknown_template_fields,
)
from .notifiers import BaseNotifier, EmailNotifier, PlatformNotifier, WebhookNotifier
from .probe import PlatformProbe, ServiceProbe, parse_service_targets
from .state_machine import Transition, WatchState, WatchStateMachine
from .store import WatchStore


PLUGIN_NAME = "astrbot_plugin_qq_watchdog"
# 官方 KV 存储（Star 继承的 PluginKVStoreMixin）中绑定记录的 key。
_KV_BINDINGS_KEY = "watchdog.bindings"
# 用户输入的敏感值只以 MD5 摘要形式存放，绝不写入原值。
_KV_SECRET_FP_KEY = "watchdog.secret_fingerprint"
# 未送达告警队列最长保留时长（秒）：超过后不再补发。
_UNDELIVERED_TTL = 24 * 3600

# 中文命令别名（与英文 /wd_* 一一对应，均走同一处理器与管理员校验）。
# 统一用 /看门狗 前缀，避免 /状态、/统计 等裸短名与其他插件冲突。
COMMAND_ALIASES: dict[str, set[str]] = {
    "wd_status": {"看门狗状态"},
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


def md5_fingerprint(value: str) -> str:
    """把用户输入的值算成 32 位小写 MD5 摘要；空值返回空串。

    MD5 仅用作"指纹/比对标识"，不是加密也不是安全凭据：
    SMTP 授权码原值仍由框架配置提供，插件自身落盘只保留该摘要。
    ``usedforsecurity=False`` 让 FIPS 等禁用 MD5 的环境也能计算指纹。
    """
    text = (value or "").strip()
    if not text:
        return ""
    return hashlib.md5(text.encode("utf-8"), usedforsecurity=False).hexdigest()


def _now_text() -> str:
    """本地时区的可读时间，用于告警正文（FR-3.1）。"""
    return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")


def _in_quiet_hours(quiet: str, now: datetime | None = None) -> bool:
    """判断当前是否处于静默时段。

    支持多段（逗号/分号分隔，如 "23:00-07:00,12:00-13:30"）与跨午夜段；
    格式非法或空串返回 False。
    """
    quiet = (quiet or "").strip()
    if not quiet:
        return False
    now = now or datetime.now()
    cur = now.hour * 60 + now.minute
    for part in re.split(r"[,，;；]", quiet):
        part = part.strip()
        if not part or "-" not in part:
            continue
        try:
            start_s, end_s = [x.strip() for x in part.split("-", 1)]
            sh, sm = (int(x) for x in start_s.split(":"))
            eh, em = (int(x) for x in end_s.split(":"))
            if not (
                0 <= sh <= 23 and 0 <= eh <= 23 and 0 <= sm <= 59 and 0 <= em <= 59
            ):
                continue
        except (ValueError, AttributeError):
            continue
        start = sh * 60 + sm
        end = eh * 60 + em
        if start == end:
            continue
        if start < end:
            if start <= cur < end:
                return True
        elif cur >= start or cur < end:
            return True
    return False


def _parse_weekdays(raw: Any) -> set[int]:
    """把 quiet_weekdays 配置解析成 Python weekday 集合（0=周一）。"""
    mapping = {
        "mon": 0,
        "tue": 1,
        "wed": 2,
        "thu": 3,
        "fri": 4,
        "sat": 5,
        "sun": 6,
        "1": 0,
        "2": 1,
        "3": 2,
        "4": 3,
        "5": 4,
        "6": 5,
        "7": 6,
    }
    if isinstance(raw, str):
        raw = re.split(r"[,，;；\s]+", raw)
    result: set[int] = set()
    if isinstance(raw, (list, tuple)):
        for item in raw:
            key = str(item).strip().lower()
            if key in mapping:
                result.add(mapping[key])
    return result


def _is_quiet_now(
    quiet_hours: str,
    weekdays: Any = None,
    dates: Any = None,
    now: datetime | None = None,
) -> bool:
    """综合静默时段 / 生效星期 / 全天静默日期，判断此刻是否静默。"""
    now = now or datetime.now()
    if isinstance(dates, str):
        dates = re.split(r"[,，;；\s]+", dates)
    if isinstance(dates, (list, tuple)):
        date_tokens = {str(x).strip() for x in dates if str(x).strip()}
        if date_tokens and (
            now.strftime("%Y-%m-%d") in date_tokens
            or now.strftime("%m-%d") in date_tokens
        ):
            return True
    days = _parse_weekdays(weekdays)
    if days and now.weekday() not in days:
        return False
    return _in_quiet_hours(quiet_hours, now)


def _safe_int(value: Any, default: int) -> int:
    """宽容地把配置值转成整数；非法值回退默认。"""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _day_key(ts: float) -> str:
    """本地日期键（YYYY-MM-DD），供按天统计使用。"""
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


def _empty_day() -> dict[str, Any]:
    """一天的统计桶初始值。"""
    return {
        "offline_count": 0,
        "offline_seconds": 0.0,
        "max_offline_seconds": 0.0,
        "recover_count": 0,
        "recover_sum_seconds": 0.0,
    }


def _sum_days(days: dict[str, Any], keys: list[str]) -> dict[str, Any]:
    """把若干天（keys）的统计桶相加；缺失的日期按空桶处理。"""
    total = _empty_day()
    for key in keys:
        day = days.get(key)
        if not isinstance(day, dict):
            continue
        total["offline_count"] += int(day.get("offline_count", 0) or 0)
        total["offline_seconds"] += float(day.get("offline_seconds", 0.0) or 0.0)
        total["max_offline_seconds"] = max(
            total["max_offline_seconds"],
            float(day.get("max_offline_seconds", 0.0) or 0.0),
        )
        total["recover_count"] += int(day.get("recover_count", 0) or 0)
        total["recover_sum_seconds"] += float(
            day.get("recover_sum_seconds", 0.0) or 0.0
        )
    return total


def _fmt_ts(ts: Any) -> str:
    """把时间戳格式化为本地可读时间；0/非法值返回破折号。"""
    try:
        val = float(ts or 0)
    except (TypeError, ValueError):
        return "—"
    if val <= 0:
        return "—"
    return datetime.fromtimestamp(val).strftime("%m-%d %H:%M:%S")


def _parse_hhmm(value: Any) -> tuple[int, int] | None:
    """解析 HH:MM 配置；非法返回 None。"""
    text = str(value or "").strip()
    if ":" not in text:
        return None
    hour_s, minute_s = text.split(":", 1)
    try:
        hour, minute = int(hour_s), int(minute_s)
    except (TypeError, ValueError):
        return None
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None
    return hour, minute


def _quiet_config_error(quiet: Any) -> str:
    """检查 quiet_hours 配置格式，返回第一个非法片段（空串表示合法）。"""
    text = str(quiet or "").strip()
    if not text:
        return ""
    for part in re.split(r"[,，;；]", text):
        part = part.strip()
        if not part:
            continue
        if "-" not in part:
            return part
        start_s, end_s = part.split("-", 1)
        if _parse_hhmm(start_s) is None or _parse_hhmm(end_s) is None:
            return part
    return ""


def _metrics_label(value: Any) -> str:
    """转义 Prometheus 标签值。"""
    return str(value).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


class QQWatchdogPlugin(Star):
    """QQ 看门狗插件主类。"""

    def __init__(self, context: Context, config: AstrBotConfig | None = None) -> None:
        # 官方写法：super().__init__(context) 后自行持有 config（Star.__init__ 忽略 config 参数）。
        super().__init__(context)
        self.context = context
        # 框架总会注入插件 config；独立测试时可注入轻量 dict 适配器。
        # 绝不用 AstrBotConfig() 无参构造兜底——那会读写全局默认配置，产生副作用。
        self.config = config if config is not None else {}
        self._task: asyncio.Task | None = None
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

        # 渠道熔断器：单渠道连续失败达阈值后临时跳过（内存态）。
        self._breaker = ChannelBreaker(
            threshold=_safe_int(self._cfg("channel_breaker_threshold", 3), 3),
            cooldown=_safe_int(self._cfg("channel_breaker_cooldown", 300), 300),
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
    def _cfg(self, key: str, default: Any = None) -> Any:
        """读取配置，缺失时返回默认值。"""
        try:
            val = self.config.get(key, default)
        except Exception:  # noqa: BLE001
            val = default
        return default if val is None else val

    def _set_cfg(self, key: str, value: Any) -> None:
        """写入配置并保存；dict 兜底（测试环境）下只改内存。"""
        try:
            self.config[key] = value
            save = getattr(self.config, "save_config", None)
            if callable(save):
                save()
        except Exception as exc:  # noqa: BLE001
            self.logger.warning("保存配置失败: %s", exc)

    def _migrate_legacy_config(self) -> None:
        """把旧版嵌套 channels 配置迁移到新版扁平字段（一次性、幂等）。

        旧版把渠道塞进 channels dict；新版改为顶层扁平字段以适配 WebUI 表单。
        迁移条件：尚无扁平开关字段，且旧 channels 里存在非空配置。
        迁移后写回配置；失败不致命（下次启动会重试），仅记日志。
        """
        flat_keys = ("email_enable", "webhook_enable", "platform_enable")
        try:
            if any(k in self.config for k in flat_keys):
                return  # 已是新格式或已迁移过
            legacy = self.config.get("channels", {})
            if not isinstance(legacy, dict) or not legacy:
                return

            email = legacy.get("email", {}) or {}
            hook = legacy.get("webhook", {}) or {}
            # 平台渠道：取 qq_official / webchat 中任一启用的
            platform = {}
            for pk in ("qq_official", "webchat"):
                psub = legacy.get(pk, {}) or {}
                if isinstance(psub, dict) and psub.get("enable"):
                    platform = psub
                    self.config["platform_channel"] = pk
                    break

            mapping: dict[str, Any] = {}
            if isinstance(email, dict) and any(email.values()):
                mapping.update(
                    {
                        "email_enable": bool(email.get("enable", False)),
                        "email_smtp_host": str(email.get("smtp_host", "")),
                        "email_smtp_port": int(email.get("smtp_port", 465) or 465),
                        "email_use_ssl": bool(email.get("use_ssl", True)),
                        "email_username": str(email.get("username", "")),
                        "email_password": str(email.get("password", "")),
                        "email_sender": str(email.get("sender", "")),
                        "email_recipients": str(email.get("recipients", "")),
                    }
                )
            if isinstance(hook, dict) and any(hook.values()):
                mapping.update(
                    {
                        "webhook_enable": bool(hook.get("enable", False)),
                        "webhook_url": str(hook.get("url", "")),
                        "webhook_secret": str(hook.get("secret", "")),
                    }
                )
            if platform:
                mapping["platform_enable"] = bool(platform.get("enable", False))
                mapping["platform_umo"] = str(platform.get("umo", ""))

            if not mapping:
                return
            for k, v in mapping.items():
                self.config[k] = v
            save = getattr(self.config, "save_config", None)
            if callable(save):
                save()
            self.logger.info("已将旧版渠道配置迁移到新版扁平字段")
        except Exception as exc:  # noqa: BLE001
            self.logger.warning("旧配置迁移失败(将按原样继续): %s", exc)

    def _channels_cfg(self) -> dict[str, Any]:
        """返回统一 channels 结构供渠道构造/命令使用。

        兼容两代配置：
          * 新配置（扁平字段 email_enable / webhook_enable / platform_enable …）
            由顶层的扁平字段组装，WebUI 表单直接对应，无需编辑 JSON。
          * 旧配置（嵌套 channels dict）原样返回，保证升级后已填配置不丢失。
        判定依据：只要出现任一新字段键（含值为 False 的开关），即按新格式解析。
        """
        flat_keys = (
            "email_enable",
            "webhook_enable",
            "platform_enable",
            "email_smtp_host",
            "email_recipients",
        )
        is_flat = any(k in self.config for k in flat_keys)
        if not is_flat:
            legacy = self._cfg("channels", {})
            return legacy if isinstance(legacy, dict) else {}

        # 邮件渠道
        email = {
            "enable": bool(self._cfg("email_enable", False)),
            "smtp_host": str(self._cfg("email_smtp_host", "")),
            "smtp_port": int(self._cfg("email_smtp_port", 465) or 465),
            "use_ssl": bool(self._cfg("email_use_ssl", True)),
            "use_tls": not bool(self._cfg("email_use_ssl", True)),
            "username": str(self._cfg("email_username", "")),
            "password": str(self._cfg("email_password", "")),
            "sender": str(self._cfg("email_sender", "")),
            "recipients": str(self._cfg("email_recipients", "")),
        }

        # 平台会话渠道：platform_channel 决定落到 qq_official / webchat
        platform_name = str(self._cfg("platform_channel", "webchat") or "webchat")
        if platform_name not in ("qq_official", "webchat"):
            platform_name = "webchat"
        platform_sub = {
            "enable": bool(self._cfg("platform_enable", False)),
            "umo": str(self._cfg("platform_umo", "")),
        }

        channels: dict[str, Any] = {
            "email": email,
            "webhook": {
                "enable": bool(self._cfg("webhook_enable", False)),
                "url": str(self._cfg("webhook_url", "")),
                "secret": str(self._cfg("webhook_secret", "")),
                "webhook_type": str(self._cfg("webhook_type", "generic") or "generic"),
            },
            platform_name: platform_sub,
            # 另一个平台渠道保持关闭，供 /wd_bind 等列举时使用。
            ("webchat" if platform_name == "qq_official" else "qq_official"): {
                "enable": False,
                "umo": "",
            },
        }
        return channels

    def _channels_config_warnings(self) -> list[str]:
        """校验已启用渠道的必填参数，返回人可读的问题列表（不阻断运行）。"""
        problems: list[str] = []
        ch = self._channels_cfg()
        email = ch.get("email", {})
        if email.get("enable"):
            if not str(email.get("smtp_host", "")).strip():
                problems.append("邮件：未填 SMTP 服务器")
            if not str(email.get("username", "")).strip():
                problems.append("邮件：未填邮箱账号")
            if not str(email.get("password", "")).strip():
                problems.append("邮件：未填授权码")
            if not str(email.get("recipients", "")).strip():
                problems.append("邮件：未填收件人")
        hook = ch.get("webhook", {})
        if hook.get("enable") and not str(hook.get("url", "")).strip():
            problems.append("Webhook：未填地址")
        return problems

    def _channels_health_text(self) -> str:
        """渠道健康 + 配置体检文本，供 /wd_status 与 /wd_probe 复用。"""
        ch_text = ", ".join(n.name for n in self._build_notifiers()) or "none"
        warnings = self._channels_config_warnings()
        if warnings:
            ch_text += " ⚠️配置不全:" + ",".join(warnings)
        return ch_text

    # ------------------------------------------------------------------
    # 会话绑定：官方 KV 存储 + 隔离对话(unique_session)稳定性检测
    # ------------------------------------------------------------------
    def _unique_session_enabled(self, umo: str) -> bool | None:
        """读取当前会话生效的隔离对话开关；框架不可用时返回 None。

        官方 send-message.html 警告：群消息 session_id 会随
        ``platform_settings.unique_session`` 开关改变格式。
        """
        try:
            get_config = getattr(self.context, "get_config", None)
            cfg = get_config(umo) if callable(get_config) else None
            ps = cfg.get("platform_settings", {}) if cfg is not None else {}
            if isinstance(ps, dict) and "unique_session" in ps:
                return bool(ps["unique_session"])
        except Exception:  # noqa: BLE001 - 读取失败不影响主流程
            pass
        return None

    async def _load_bindings(self) -> None:
        """从官方 KV 存储载入绑定，兼容旧 state.json 并一次性迁移。

        官方 KV（Star 继承的 PluginKVStoreMixin）用于"配置信息或临时数据"；
        状态快照 / 事件日志 / 未送达告警仍由 WatchStore 落在
        ``data/plugin_data/<name>/`` 大文件目录。独立实例化（单测）未注入
        plugin_id、KV 不可用时静默回退到 state.json。
        """
        bindings: dict[str, str] = {}
        meta: dict[str, dict[str, Any]] = {}
        kv: Any = None
        try:
            kv = await self.get_kv_data(_KV_BINDINGS_KEY, None)
        except Exception:  # noqa: BLE001 - KV 不可用则回退文件存储
            pass
        if isinstance(kv, dict):
            for channel, rec in kv.items():
                if isinstance(rec, dict):
                    umo = str(rec.get("umo", "") or "")
                    if umo:
                        bindings[str(channel)] = umo
                        meta[str(channel)] = {
                            k: v for k, v in rec.items() if k != "umo"
                        }
                elif isinstance(rec, str) and rec:
                    bindings[str(channel)] = rec

        migrated = False
        for channel, umo in self.store.get_bindings().items():
            if channel not in bindings:
                bindings[channel] = umo
                meta[channel] = {
                    "unique_session": self._unique_session_enabled(umo),
                    "ts": time.time(),
                }
                migrated = True
        self._bindings = bindings
        self._binding_meta = meta
        if migrated:
            await self._save_bindings()

    async def _save_bindings(self) -> None:
        """把绑定记录写入官方 KV；失败时回退 WatchStore，保证功能不丢。"""
        records: dict[str, Any] = {}
        for channel, umo in self._bindings.items():
            rec: dict[str, Any] = {"umo": umo}
            rec.update(self._binding_meta.get(channel, {}))
            records[channel] = rec
        try:
            await self.put_kv_data(_KV_BINDINGS_KEY, records)
        except Exception as exc:  # noqa: BLE001
            self.logger.warning("写入官方 KV 失败，回退文件存储: %s", exc)
            for channel, umo in self._bindings.items():
                self.store.set_binding(channel, umo)

    # ------------------------------------------------------------------
    # 输入值 MD5 指纹：只存摘要，绝不落盘或回显原值
    # ------------------------------------------------------------------
    async def _load_secret_fingerprint(self) -> None:
        """载入已存指纹，并把当前配置里的授权码按 MD5 同步为指纹。

        - 官方 KV 优先，KV 不可用/无记录时回退 ``state.json``。
        - 配置里授权码为空时保留已存指纹，不清空（避免误删历史记录）。
        - 只把 32 位摘要写进 KV/state.json；授权码原值始终不落插件数据文件。
        """
        stored = ""
        try:
            kv = await self.get_kv_data(_KV_SECRET_FP_KEY, None)
            if isinstance(kv, str):
                stored = kv
        except Exception:  # noqa: BLE001 - KV 不可用则回退文件存储
            pass
        if not stored:
            stored = self.store.get_secret_fingerprint()
        self._secret_fp = stored

        current = md5_fingerprint(str(self._cfg("email_password", "") or ""))
        if current and current != self._secret_fp:
            self._secret_fp = current
            await self._save_secret_fingerprint()

    async def _save_secret_fingerprint(self) -> None:
        """把摘要写入官方 KV；失败时回退 WatchStore，保证指纹不丢。"""
        try:
            await self.put_kv_data(_KV_SECRET_FP_KEY, self._secret_fp)
        except Exception as exc:  # noqa: BLE001
            self.logger.warning("写入 MD5 指纹到官方 KV 失败，回退文件存储: %s", exc)
            self.store.set_secret_fingerprint(self._secret_fp)

    def _fingerprint_short(self) -> str:
        """只暴露指纹前 8 位用于展示/审计。"""
        return self._secret_fp[:8] if self._secret_fp else "—"

    def _warn_if_session_binding_stale(self, channel: str, umo: str) -> None:
        """隔离对话开关变化会让长期存储的 UMO 失效，提示重新 /wd_bind。"""
        recorded = self._binding_meta.get(channel, {}).get("unique_session")
        if recorded is None:
            return
        current = self._unique_session_enabled(umo)
        if current is not None and bool(current) != bool(recorded):
            self.logger.warning(
                "会话 %s 的隔离对话(unique_session)开关已变化(%s -> %s)，"
                "绑定的 UMO 可能失效，请在目标会话重新执行 /wd_bind",
                channel,
                recorded,
                current,
            )

    def _resolve_platform_id(self, target_override: str | None = None) -> str:
        """把 watch_target 解析为实际的平台实例 ID（可传 target_override 指定目标）。

        AstrBot v4.30.5 支持多机器人：平台实例的 ``meta.id`` 是配置里的
        唯一 ID（如「绘梨衣」），而 ``meta.name`` 才是适配器类型
        （如 aiocqhttp）。若直接用 ``aiocqhttp`` 作为 platform_id，
        get_platform_inst 与消息心跳都匹配不上，会造成"端在线却判下线"的误报。

        解析优先级：精确命中实例 ID > 命中适配器类型名（取第一个实例）> 原值。
        """
        target = (
            str(target_override)
            if target_override is not None and str(target_override).strip()
            else str(self._cfg("watch_target", "aiocqhttp") or "aiocqhttp")
        )
        # 通用服务目标不是平台实例，直接返回名称（由 ServiceProbe 探活）。
        if target in getattr(self, "_service_spec_by_label", {}):
            return target
        mgr = getattr(self.context, "platform_manager", None)
        insts = list(getattr(mgr, "platform_insts", None) or [])
        metas: list[tuple[str, str]] = []
        for inst in insts:
            try:
                meta = inst.meta()
                metas.append((str(meta.id), str(meta.name)))
            except Exception:  # noqa: BLE001 - 单个实例异常不影响整体
                continue

        for pid, _name in metas:
            if pid == target:
                return target
        for pid, name in metas:
            if name == target:
                # 每轮探活/每条消息都会调用本方法：解析结果未变时不重复打日志，
                # 仅在首次解析或目标实例发生变化时提示一次（多目标按 target 分别记录）。
                if self._last_resolved_platform.get(target) != pid:
                    self._last_resolved_platform[target] = pid
                    self.logger.info(
                        "watch_target '%s' 是适配器类型，已解析到平台实例 '%s'",
                        target,
                        pid,
                    )
                return pid
        if metas:
            self.logger.warning(
                "watch_target '%s' 未匹配到平台实例；现有实例: %s",
                target,
                ", ".join(pid for pid, _ in metas) or "none",
            )
        return target

    def _configured_targets(self) -> list[str]:
        """生效的监控目标列表：watch_targets 非空时覆盖 watch_target，去重保序。"""
        raw = self._cfg("watch_targets", [])
        if isinstance(raw, str):
            raw = raw.replace("；", ",").replace(";", ",").split(",")
        targets: list[str] = []
        if isinstance(raw, (list, tuple)):
            for item in raw:
                text = str(item).strip()
                if text and text not in targets:
                    targets.append(text)
        if not targets:
            targets = [str(self._cfg("watch_target", "aiocqhttp") or "aiocqhttp")]
        return targets

    def _new_state_machine(self) -> WatchStateMachine:
        """按配置阈值构造一个状态机实例（每个目标独立一份）。"""
        return WatchStateMachine(
            offline_threshold=_safe_int(self._cfg("offline_threshold", 3), 3),
            online_threshold=_safe_int(self._cfg("online_threshold", 2), 2),
            alert_cooldown=_safe_int(self._cfg("alert_cooldown", 600), 600),
        )

    def _load_target_state(self, target: str) -> dict | None:
        """读取某目标的状态快照；主目标兼容旧版顶层 state。"""
        states = self.store.get_states()
        saved = states.get(target)
        if saved is None and target == self._primary_target:
            saved = self.store.get_state()
        return saved if isinstance(saved, dict) else None

    def _persist_target_state(self, target: str, sm: WatchStateMachine) -> None:
        """持久化某目标快照；主目标同步写旧版顶层 state 保持兼容。"""
        snap = sm.snapshot.to_dict()
        states = self.store.get_states()
        states[target] = snap
        self.store.set_states(states)
        if target == self._primary_target:
            self.store.set_state(snap)

    def _make_probe(self, target: str) -> Any:
        """按目标构造探活器：服务目标用 ServiceProbe，平台目标用 PlatformProbe。"""
        spec = self._service_spec_by_label.get(target)
        if spec is not None:
            return ServiceProbe(spec, timeout=float(self._cfg("probe_timeout", 5) or 5))
        raw_groups = self._cfg("watch_groups", [])
        if isinstance(raw_groups, str):
            raw_groups = re.split(r"[,，;；\s]+", raw_groups)
        groups = (
            [str(g).strip() for g in raw_groups if str(g).strip()]
            if isinstance(raw_groups, (list, tuple))
            else []
        )
        return PlatformProbe(
            context=self.context,
            platform_id=self._resolve_platform_id(target),
            http_status_url=str(self._cfg("http_status_url", "")),
            heartbeat_timeout=_safe_int(self._cfg("heartbeat_timeout", 120), 120),
            timeout=float(self._cfg("probe_timeout", 5) or 5),
            check_login_info=bool(self._cfg("check_login_info", False)),
            watch_groups=groups,
            group_idle_timeout=float(self._cfg("group_idle_timeout", 0) or 0),
            group_last_msg=self._group_last_msg,
        )

    def _init_probe(self) -> None:
        """按配置构造探活器（主目标 + 附加目标）。"""
        self.probe = self._make_probe(self._primary_target)
        self._extra_probes = {
            target: self._make_probe(target) for target in self._targets[1:]
        }

    # ------------------------------------------------------------------
    # 生命周期（FR-8.3）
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
            self._cfg("probe_interval", 30),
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
        self.logger.info("监控已停止")

    async def _watch_loop(self) -> None:
        """周期探活主循环：单次异常不影响下一轮（FR-8.1）。"""
        # 先让 AstrBot 完成平台加载，避免刚启动时误判下线。
        await asyncio.sleep(5)
        while not self._stop_event.is_set():
            interval = max(5, int(self._cfg("probe_interval", 30)))
            try:
                if self._cfg("enabled", True):
                    await self._run_probe_cycle()
                else:
                    await self._maybe_daily_summary()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                self.logger.error("探活周期异常: %s: %s", type(exc).__name__, exc)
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
        try:
            await self._maybe_daily_summary()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            self.logger.warning("每日摘要异常: %s: %s", type(exc).__name__, exc)

    async def _run_target_cycle(
        self, target: str, sm: WatchStateMachine, probe: Any
    ) -> list[tuple[str, str, WatchStateMachine]]:
        """对单个目标执行一次探活 → 状态推进；返回本轮待发告警动作列表。"""
        # 平台实例可能在 initialize 之后才加载完成，每轮动态解析实例 ID。
        probe.platform_id = self._resolve_platform_id(target)
        result = await probe.probe()
        muted = sm.is_muted() or self._quiet_now()
        # 下线告警视为紧急：静默时段仍可发送（可配置）。
        urgent = result is not None and not result.ok
        urgent_ok = urgent and bool(self._cfg("quiet_urgent_exception", True))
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
            # 恢复后清除本次离线的确认/升级级别，下次掉线重新计时。
            sm.snapshot.acked = False
            sm.snapshot.escalated = False
            sm.snapshot.escalate_level = 0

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
        # 只保留最近 60 天，避免无限增长。
        cutoff = _day_key(now - 60 * 86400)
        bucket["days"] = {
            k: v for k, v in days.items() if isinstance(k, str) and k >= cutoff
        }
        buckets[target] = bucket
        stats["targets"] = buckets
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

    def _escalate_due(
        self, now: float, muted: bool = False, sm: WatchStateMachine | None = None
    ) -> bool:
        """是否该发“未确认升级通知”（兼容单级布尔接口）。"""
        return self._next_escalation(now, muted=muted, sm=sm) is not None

    def _quiet_now(self, now: Any = None) -> bool:
        """当前是否处于静默（支持多段时段、生效星期、全天静默日期）。"""
        return _is_quiet_now(
            str(self._cfg("quiet_hours", "") or ""),
            self._cfg("quiet_weekdays", []),
            self._cfg("quiet_dates", []),
            now,
        )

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
                base, groups, timeout=float(self._cfg("probe_timeout", 5) or 5)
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

    async def _render_daily_summary(
        self, now: datetime | None = None
    ) -> tuple[str, str]:
        """渲染每日摘要：昨日与近 7 天可用率 / 掉线次数 / 离线时长。"""
        now = now or datetime.now()
        now_ts = now.timestamp()
        umo = str(self._cfg("platform_umo", "") or "") or None
        locale = await self._get_locale_for(umo)
        date_label = datetime.fromtimestamp(now_ts - 86400).strftime("%Y-%m-%d")
        title = t("daily_title", locale, date=date_label)
        lines: list[str] = []
        y_keys = [_day_key(now_ts - 86400)]
        w_keys = [_day_key(now_ts - 86400 - i * 86400) for i in range(7)]
        for tgt in self._targets:
            bucket = self._stats_bucket(tgt)
            days = bucket.get("days") if isinstance(bucket.get("days"), dict) else {}
            yd = _sum_days(days, y_keys)
            wk = _sum_days(days, w_keys)
            up_y = max(0.0, 100.0 * (1.0 - float(yd["offline_seconds"]) / 86400.0))
            up_w = max(
                0.0, 100.0 * (1.0 - float(wk["offline_seconds"]) / (7 * 86400.0))
            )
            lines.append(
                t(
                    "cmd_daily_line",
                    locale,
                    target=tgt,
                    uptime=f"{up_y:.2f}",
                    offline=yd["offline_count"],
                    offline_time=(
                        format_duration(yd["offline_seconds"], locale)
                        if yd["offline_seconds"] > 0
                        else "—"
                    ),
                )
            )
            lines.append(
                t(
                    "cmd_daily_week",
                    locale,
                    uptime=f"{up_w:.2f}",
                    offline=wk["offline_count"],
                )
            )
        return title, "\n".join(lines) if lines else title

    # ------------------------------------------------------------------
    # 告警渲染与分发
    # ------------------------------------------------------------------
    async def _render_alert(
        self,
        event: str,
        *,
        umo: str | None = None,
        failures: int = 0,
        reason: str = "",
        duration: float = 0.0,
        target: str | None = None,
        flap_count: int = 0,
        level: int = 0,
    ) -> tuple[str, str]:
        """渲染标题与正文。event: offline / recover / repeat / test。

        按官方 i18n 规范，语言查询传入 UMO 以读取会话实际生效的配置；
        后台告警没有消息会话时回退到默认配置。
        """
        locale = "zh-CN"
        try:
            # Context.get_locale 是 async 协程，必须 await。
            get_locale = getattr(self.context, "get_locale", None)
            if callable(get_locale):
                locale = (await get_locale(umo)) or "zh-CN"
        except Exception:  # noqa: BLE001
            pass
        target_label = target or str(
            self._cfg("watch_target", "aiocqhttp") or "aiocqhttp"
        )
        is_off = event in ("offline", "repeat", "escalate", "flap")

        if event == "repeat":
            action_key, title_key, body_key = (
                "action_offline",
                "alert_title_repeat",
                "alert_repeat",
            )
        elif event == "escalate":
            action_key, title_key, body_key = (
                "action_offline",
                "alert_title_escalate",
                "alert_escalate",
            )
        elif event == "flap":
            action_key, title_key, body_key = (
                "action_offline",
                "alert_title_flap",
                "alert_flap",
            )
        elif is_off:
            action_key, title_key, body_key = (
                "action_offline",
                "alert_title_offline",
                "alert_offline",
            )
        else:
            action_key, title_key, body_key = (
                "action_recover",
                "alert_title_recover",
                "alert_recover",
            )
        if event == "test":
            event_text = t("event_test", locale)
        elif event == "repeat":
            event_text = t("event_repeat", locale)
        elif event == "escalate":
            event_text = t("event_escalate", locale)
        elif event == "flap":
            event_text = t("event_flap", locale)
        elif is_off:
            event_text = t("event_offline", locale)
        else:
            event_text = t("event_recover", locale)

        params = {
            "event": event_text,
            "target": target_label,
            "time": _now_text(),
            "reason": reason or ("—" if not is_off else "unknown"),
            "failures": failures,
            "action": t(action_key, locale),
            "duration": format_duration(duration, locale),
            "flap_count": flap_count,
            "flap_window": format_duration(
                _safe_int(self._cfg("flap_window", 0), 0), locale
            ),
            "level": level,
        }

        # 按事件类型选择 WebUI 自定义模板；空串用内置文案，非法占位符回退内置。
        template_key = {
            "offline": "alert_template",
            "test": "alert_template",
            "recover": "recover_template",
            "repeat": "repeat_template",
            "escalate": "escalate_template",
            "flap": "flap_template",
        }.get(event, "alert_template")
        custom = self._cfg(template_key, "")
        if event == "test":
            custom = self._cfg("alert_template", "")
        if custom:
            try:
                body = str(custom).format(**params)
            except (KeyError, IndexError, ValueError):
                body = t(body_key, locale, **params)
        else:
            body = t(body_key, locale, **params)
        title = t(title_key, locale, target=target_label)
        if event == "test":
            title = f"{title} [{t('event_test', locale)}]"
        return title, body

    def _build_notifiers(self, channel_filter: str | None = None) -> list[BaseNotifier]:
        """按 channel_order 构造渠道列表（仅启用且参数完整的渠道）。

        * 新 schema 用 'platform' 作渠道名，此处解析为实际启用的
          qq_official / webchat；同时兼容旧配置里直接写具体平台名。
        * 必填参数缺失的渠道跳过并记录日志，避免用半配置发信导致异常。
        """
        ch_cfg = self._channels_cfg()
        order = self._cfg("channel_order", ["email", "webhook", "platform"])
        if not isinstance(order, list) or not order:
            order = ["email", "webhook", "platform"]
        bindings = self._bindings or self.store.get_bindings()
        result: list[BaseNotifier] = []
        seen: set[str] = set()  # 重复添加防护：同一渠道只构造一次

        # 把别名 platform 展开为实际平台渠道 key（取当前启用者）。
        expanded: list[str] = []
        platform_keys = [
            k for k in ("qq_official", "webchat") if ch_cfg.get(k, {}).get("enable")
        ]
        for name in order:
            name = str(name)
            if name == "platform":
                expanded.extend(platform_keys or ["webchat"])
            else:
                expanded.append(name)

        for raw_name in expanded:
            name = str(raw_name)
            if name in seen:
                continue
            seen.add(name)
            if channel_filter and channel_filter not in (name, "platform"):
                continue
            sub = ch_cfg.get(name, {})
            if not isinstance(sub, dict) or not sub.get("enable", False):
                continue

            if name == "email":
                recipients_raw = sub.get("recipients", "")
                recipients = (
                    recipients_raw
                    if isinstance(recipients_raw, list)
                    else [
                        x.strip()
                        for x in str(recipients_raw).replace(";", ",").split(",")
                        if x.strip()
                    ]
                )
                # 参数完整性校验：缺任一必填项则跳过并提示。
                missing = [
                    label
                    for label, val in (
                        ("SMTP 服务器", sub.get("smtp_host", "")),
                        ("邮箱账号", sub.get("username", "")),
                        ("授权码", sub.get("password", "")),
                        ("收件人", recipients),
                    )
                    if not val
                ]
                if missing:
                    self.logger.warning(
                        "邮件渠道已启用但缺少参数(%s)，跳过发送",
                        "、".join(missing),
                    )
                    continue
                result.append(
                    EmailNotifier(
                        smtp_host=str(sub.get("smtp_host", "")),
                        smtp_port=int(sub.get("smtp_port", 465) or 465),
                        username=str(sub.get("username", "")),
                        password=str(sub.get("password", "")),
                        sender=str(sub.get("sender", "")),
                        recipients=recipients,
                        use_tls=bool(sub.get("use_tls", True)),
                        use_ssl=bool(sub.get("use_ssl", False)),
                    )
                )
            elif name in ("qq_official", "webchat"):
                # 两者都走 context.send_message；UMO 来自 /wd_bind 绑定。
                umo = str(sub.get("umo", "") or bindings.get(name, ""))
                if not umo:
                    self.logger.warning(
                        "平台渠道 %s 已启用但未绑定会话(umo)，跳过", name
                    )
                    continue
                self._warn_if_session_binding_stale(name, umo)
                result.append(PlatformNotifier(self.context, name, umo))
            elif name == "webhook":
                url = str(sub.get("url", "")).strip()
                if not url:
                    self.logger.warning("Webhook 已启用但未填地址，跳过发送")
                    continue
                result.append(
                    WebhookNotifier(
                        url=url,
                        secret=str(sub.get("secret", "")),
                        webhook_type=str(
                            sub.get("webhook_type", "generic") or "generic"
                        ),
                    )
                )
        return result

    async def _get_locale_for(self, umo: str | None = None) -> str:
        """读取指定会话（或默认配置）的语言，失败回退 zh-CN。"""
        try:
            get_locale = getattr(self.context, "get_locale", None)
            if callable(get_locale):
                locale = await get_locale(umo)
                if locale:
                    return str(locale)
        except Exception:  # noqa: BLE001
            pass
        return "zh-CN"

    async def _build_alert_button_row(self, event: str, target_label: str) -> dict:
        """构造平台渠道告警附带的交互按钮行。"""
        umo = str(self._cfg("platform_umo", "") or "") or None
        locale = await self._get_locale_for(umo)
        buttons: list[dict[str, Any]] = []
        if event != "recover":
            buttons.append(
                {
                    "id": "watchdog:ack",
                    "label": t("btn_label_ack", locale),
                    "data": {"target": target_label},
                    "style": "primary",
                }
            )
        buttons.append(
            {
                "id": "watchdog:probe",
                "label": t("btn_label_probe", locale),
                "data": {"target": target_label},
                "style": "default",
            }
        )
        if event != "recover":
            buttons.append(
                {
                    "id": "watchdog:mute60",
                    "label": t("btn_label_mute", locale),
                    "data": {},
                    "style": "default",
                }
            )
        return {
            "buttons": buttons,
            "fallback_text": t("btn_fallback_text", locale),
            "action_timeout": 3600,
        }

    async def _emit_alert(
        self,
        event: str,
        *,
        target: str | None = None,
        sm: WatchStateMachine | None = None,
        channels: list[str] | None = None,
    ) -> None:
        """渲染并分发一条告警，记录结果；全失败时落盘未送达。"""
        target_label = target or self._primary_target
        sm = sm or self.sm
        title, body = await self._render_alert(
            event,
            umo=str(self._cfg("platform_umo", "") or "") or None,
            failures=(
                sm.snapshot.fail_streak
                if event in ("offline", "repeat", "escalate", "flap")
                else 0
            ),
            reason=sm.snapshot.last_error,
            duration=self._offline_duration_seconds(sm),
            target=target_label,
            flap_count=int(sm.snapshot.flap_count or 0),
            level=int(sm.snapshot.escalate_level or 0),
        )
        await self._send_rendered(event, title, body, target_label, channels=channels)

    async def _render_aggregate_alert(
        self,
        event: str,
        items: list[tuple[str, str, WatchStateMachine]],
    ) -> tuple[str, str]:
        """渲染多目标汇总告警（offline/recover）。"""
        umo = str(self._cfg("platform_umo", "") or "") or None
        locale = await self._get_locale_for(umo)
        lines: list[str] = []
        if event == "offline":
            for _ev, target, sm in items:
                lines.append(
                    t(
                        "agg_line_offline",
                        locale,
                        target=target,
                        failures=sm.snapshot.fail_streak,
                        reason=sm.snapshot.last_error or "unknown",
                    )
                )
            title = t("alert_title_agg_offline", locale, n=len(items))
            body = t(
                "alert_agg_offline",
                locale,
                time=_now_text(),
                lines="\n".join(lines),
            )
        else:
            for _ev, target, _sm in items:
                lines.append(t("agg_line_recover", locale, target=target))
            title = t("alert_title_agg_recover", locale, n=len(items))
            body = t(
                "alert_agg_recover",
                locale,
                time=_now_text(),
                lines="\n".join(lines),
            )
        custom = str(self._cfg("aggregate_template", "") or "")
        if custom:
            try:
                body = custom.format(
                    time=_now_text(),
                    lines="\n".join(lines),
                    n=len(items),
                    event=event,
                )
            except (KeyError, IndexError, ValueError):
                pass
        return title, body

    async def _emit_aggregate_alert(
        self,
        event: str,
        items: list[tuple[str, str, WatchStateMachine]],
    ) -> None:
        """发送一条多目标汇总告警。"""
        title, body = await self._render_aggregate_alert(event, items)
        label = ", ".join(target for _ev, target, _sm in items)
        await self._send_rendered(event, title, body, label)

    async def _send_rendered(
        self,
        event: str,
        title: str,
        body: str,
        target_label: str,
        *,
        channels: list[str] | None = None,
    ) -> None:
        """把渲染好的告警发到渠道并记录；全失败入未送达队列。"""
        notifiers = self._build_notifiers()
        if channels:
            allowed = set(channels)
            notifiers = [n for n in notifiers if n.name in allowed]
        if not notifiers:
            self.logger.warning("无可用告警渠道，告警未送达")
            self.store.append_event(
                {
                    "kind": "alert",
                    "event": event,
                    "target": target_label,
                    "delivered": [],
                    "reason": "no channel",
                }
            )
            return
        if event in ("offline", "recover", "repeat", "escalate"):
            row = await self._build_alert_button_row(event, target_label)
            for notifier in notifiers:
                set_row = getattr(notifier, "set_alert_button_row", None)
                if callable(set_row):
                    set_row(row)
        result = await dispatch(
            notifiers,
            title,
            body,
            mode=str(self._cfg("dispatch_mode", "sequential")),
            retries=int(self._cfg("channel_retries", 2)),
            breaker=self._breaker,
        )
        self.store.append_event(
            {
                "kind": "alert",
                "event": event,
                "target": target_label,
                "delivered": result.delivered,
                "failed": result.failed,
                "skipped": result.skipped,
            }
        )
        if not result.ok:
            # FR-5.3：全部失败 → 落盘未送达告警，等待定期重试 / 恢复补发 / /wd_resend。
            self.store.add_undelivered(
                {
                    "event": event,
                    "target": target_label,
                    "title": title,
                    "text": body,
                    "ts": time.time(),
                    "attempts": 0,
                    "last_try_ts": 0.0,
                }
            )
            self.logger.error("所有渠道均发送失败，告警已本地记录")
        else:
            self.logger.info("告警已送达: %s", ", ".join(result.delivered))

    # ------------------------------------------------------------------
    # 心跳兜底：监听被监控端消息
    # ------------------------------------------------------------------
    @filter.event_message_type(filter.EventMessageType.ALL)
    async def on_any_message(self, event: AstrMessageEvent) -> None:
        """记录最近消息时间（心跳兜底）与关注群消息时间。不打断消息处理（无 yield）。"""
        try:
            if event.get_platform_id() == self._resolve_platform_id():
                self.probe.note_message()
        except Exception:  # noqa: BLE001
            pass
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
    async def cmd_status(self, event: AstrMessageEvent) -> None:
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
        days = bucket.get("days") if isinstance(bucket.get("days"), dict) else {}
        today = days.get(_day_key(time.time())) if isinstance(days, dict) else None
        today_offline = (
            int(today.get("offline_count", 0)) if isinstance(today, dict) else 0
        )
        today_offline_time = (
            format_duration(float(today.get("offline_seconds", 0.0) or 0.0), locale)
            if today_offline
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
    async def cmd_probe(self, event: AstrMessageEvent, target: str = "") -> None:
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
    async def cmd_bind(self, event: AstrMessageEvent, channel: str = "") -> None:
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
            flat_keys = ("email_enable", "webhook_enable", "platform_enable")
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
    async def cmd_test(self, event: AstrMessageEvent, channel: str = "") -> None:
        """向指定渠道（或全部）发送测试告警。"""
        if not self._check_admin(event):
            yield event.plain_result(t("cmd_admin_only", await self._locale(event)))
            return
        # 渠道名归一化：platform 别名与旧的具体平台名都接受。
        channel = (channel or "").strip().lower()
        alias = {"mail": "email", "邮件": "email", "平台": "platform"}
        channel = alias.get(channel, channel)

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
    async def cmd_mute(self, event: AstrMessageEvent, minutes: int = 0) -> None:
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
    async def cmd_code(self, event: AstrMessageEvent, value: str = "") -> None:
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
    async def cmd_list(self, event: AstrMessageEvent) -> None:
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
    async def cmd_history(self, event: AstrMessageEvent, count: int = 10) -> None:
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
    async def cmd_stats(self, event: AstrMessageEvent) -> None:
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
            days = bucket.get("days") if isinstance(bucket.get("days"), dict) else {}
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
    async def cmd_resend(self, event: AstrMessageEvent) -> None:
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
    async def cmd_ack(self, event: AstrMessageEvent, target: str = "") -> None:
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
    async def on_btn_ack(self, event: AstrMessageEvent) -> None:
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
    async def on_btn_probe(self, event: AstrMessageEvent) -> None:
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
    async def on_btn_mute60(self, event: AstrMessageEvent) -> None:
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
    async def _web_dashboard(self):
        """插件可视化视图接口：GET 返回看板数据；POST 执行操作。"""
        from astrbot.api.web import json_response, request

        if str(getattr(request, "method", "GET")).upper() == "POST":
            payload = await request.json(default={})
            if not isinstance(payload, dict):
                payload = {}
            return json_response(
                await self._dashboard_action(
                    payload, username=getattr(request, "username", None)
                )
            )
        return json_response(self._dashboard_payload())

    async def _web_settings(self):
        """插件视图设置接口：GET 返回 schema 与当前值；POST 保存设置。"""
        from astrbot.api.web import json_response, request

        if str(getattr(request, "method", "GET")).upper() == "POST":
            payload = await request.json(default={})
            if not isinstance(payload, dict):
                payload = {}
            settings = payload.get("settings")
            if not isinstance(settings, dict):
                return json_response({"ok": False, "error": "设置数据格式错误"})
            return json_response(
                await self._save_settings(
                    settings, username=getattr(request, "username", None)
                )
            )
        return json_response(self._settings_payload())

    def _conf_schema(self) -> dict[str, Any]:
        """读取插件配置表单 schema（_conf_schema.json）。"""
        try:
            data = json.loads(
                Path(__file__)
                .with_name("_conf_schema.json")
                .read_text(encoding="utf-8-sig")
            )
        except Exception as exc:  # noqa: BLE001
            self.logger.warning("读取配置 schema 失败: %s", exc)
            return {}
        return data if isinstance(data, dict) else {}

    def _settings_i18n(self) -> dict[str, Any]:
        """读取插件中文配置文案（用于设置页展示）。"""
        path = Path(__file__).parent / ".astrbot-plugin" / "i18n" / "zh-CN.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except Exception:  # noqa: BLE001 - 文案缺失时回退 schema 原文
            return {}
        cfg = data.get("config") if isinstance(data, dict) else None
        return cfg if isinstance(cfg, dict) else {}

    def _settings_payload(self) -> dict[str, Any]:
        """构造设置页数据：字段定义（含中文文案/条件/选项）+ 当前值。

        敏感字段（邮箱授权码、Webhook 密钥等）不回传明文，只返回是否已设置；
        前端留空时不提交，后端保存时也会跳过空值。
        """
        schema = self._conf_schema()
        i18n = self._settings_i18n()
        items: dict[str, dict[str, Any]] = {}
        values: dict[str, Any] = {}
        secret_set: dict[str, bool] = {}
        for key, meta in schema.items():
            if not isinstance(meta, dict) or "type" not in meta:
                continue
            text = i18n.get(key) if isinstance(i18n.get(key), dict) else {}
            desc = text.get("description")
            hint = text.get("hint")
            labels = (
                text.get("labels") if isinstance(text.get("labels"), list) else None
            )
            if labels is None and isinstance(meta.get("labels"), list):
                labels = meta.get("labels")
            item: dict[str, Any] = {
                "type": str(meta.get("type") or "string"),
                "description": str(desc or meta.get("description") or key),
                "hint": str(hint if hint is not None else meta.get("hint") or ""),
                "secret": bool(meta.get("secret")),
            }
            for opt in ("default", "options", "condition", "placeholder"):
                if meta.get(opt) is not None:
                    item[opt] = meta.get(opt)
            for num in ("min", "max", "step"):
                if meta.get(num) is not None:
                    item[num] = meta.get(num)
            if labels:
                item["labels"] = [str(x) for x in labels]
            items[key] = item
            if item["secret"]:
                raw_value = str(self._cfg(key, "") or "")
                values[key] = ""
                secret_set[key] = bool(raw_value)
            else:
                value = self._cfg(key, meta.get("default"))
                # 选项型列表只回传合法选项，过滤历史污染值（如误存的 qq_official/webchat）。
                if (
                    item["type"] == "list"
                    and isinstance(value, (list, tuple))
                    and isinstance(meta.get("options"), list)
                    and meta.get("options")
                ):
                    allowed = [str(o) for o in meta["options"]]
                    value = [str(v) for v in value if str(v) in allowed]
                values[key] = value
        return {"schema": items, "config": values, "secret_set": secret_set}

    async def _save_settings(
        self, settings: dict[str, Any], username: str | None = None
    ) -> dict[str, Any]:
        """校验并保存设置页提交的配置，随后重建运行期对象使其立即生效。"""
        schema = self._conf_schema()
        if not isinstance(settings, dict):
            return {"ok": False, "error": "设置数据格式错误"}
        updated: dict[str, Any] = {}
        dropped: dict[str, list[str]] = {}
        for key, raw in settings.items():
            meta = schema.get(key)
            if not isinstance(meta, dict) or "type" not in meta:
                continue
            typ = str(meta.get("type") or "string")
            # 敏感字段留空表示保持原值不变。
            if bool(meta.get("secret")) and (
                raw is None or (isinstance(raw, str) and raw == "")
            ):
                continue
            if typ == "bool":
                if isinstance(raw, bool):
                    val: Any = raw
                else:
                    val = str(raw).strip().lower() in {"1", "true", "yes", "on"}
            elif typ in ("int", "float"):
                try:
                    val = int(float(raw)) if typ == "int" else float(raw)
                except (TypeError, ValueError):
                    return {"ok": False, "error": f"配置项 {key} 需要数字"}
                if meta.get("min") is not None:
                    val = max(meta["min"], val)
                if meta.get("max") is not None:
                    val = min(meta["max"], val)
            elif typ == "list":
                items_raw: Any = raw
                if items_raw is None:
                    items_raw = []
                if isinstance(items_raw, str):
                    items_raw = [items_raw]
                if not isinstance(items_raw, (list, tuple)):
                    return {"ok": False, "error": f"配置项 {key} 需要列表"}
                cleaned: list[str] = []
                for entry in items_raw:
                    # 兼容把多个值拼成一项（如 "qq_official,webchat"）的历史/误输入数据。
                    for piece in re.split(r"[,，;；\n]+", str(entry)):
                        text_val = piece.strip()
                        if text_val and text_val not in cleaned:
                            cleaned.append(text_val)
                options = meta.get("options")
                if isinstance(options, list) and options:
                    options_s = [str(o) for o in options]
                    bad = [x for x in cleaned if x not in options_s]
                    if bad:
                        # 丢弃不支持的选项（历史污染值/误输入）；全部非法时才拒绝，避免静默清空。
                        cleaned = [x for x in cleaned if x in options_s]
                        if not cleaned:
                            return {
                                "ok": False,
                                "error": (
                                    f"配置项 {key} 包含不支持的选项: {', '.join(bad)}"
                                    f"（可选值：{', '.join(options_s)}）"
                                ),
                            }
                        dropped.setdefault(key, []).extend(bad)
                    # 选项型列表按 schema 顺序归一（如渠道优先级固定 邮件→Webhook→平台会话）。
                    cleaned = [o for o in options_s if o in cleaned]
                val = cleaned
            else:
                val = "" if raw is None else str(raw)
                options = meta.get("options")
                if isinstance(options, list) and options:
                    options_s = [str(o) for o in options]
                    if val not in options_s:
                        return {
                            "ok": False,
                            "error": f"配置项 {key} 的值无效: {val}",
                        }
            updated[key] = val
        if not updated:
            return {"ok": False, "error": "没有可保存的设置项"}
        try:
            for key, val in updated.items():
                self.config[key] = val
            save = getattr(self.config, "save_config", None)
            if callable(save):
                save()
        except Exception as exc:  # noqa: BLE001
            self.logger.warning("保存设置失败: %s", exc)
            return {"ok": False, "error": f"保存配置失败: {exc}"}
        self._apply_runtime_config()
        try:
            await self._load_secret_fingerprint()
        except Exception as exc:  # noqa: BLE001
            self.logger.warning("刷新授权码指纹失败: %s", exc)
        if username:
            self.logger.info(
                "状态看板保存设置（user=%s, keys=%s）",
                username,
                ", ".join(sorted(updated)),
            )
        if dropped:
            self.logger.warning(
                "状态看板保存设置时忽略不支持的选项: %s",
                "; ".join(f"{k}={v}" for k, v in sorted(dropped.items())),
            )
        return {
            "ok": True,
            "settings": self._settings_payload(),
            "dashboard": self._dashboard_payload(),
            "dropped": dropped,
        }

    def _apply_runtime_config(self) -> None:
        """按最新配置重建渠道熔断器、监控目标、状态机与探活器，使设置立即生效。"""
        try:
            for tgt in list(self._targets):
                sm_obj = (
                    self.sm if tgt == self._primary_target else self._extra_sms.get(tgt)
                )
                if sm_obj is not None:
                    self._persist_target_state(tgt, sm_obj)
        except Exception as exc:  # noqa: BLE001
            self.logger.warning("保存设置前持久化状态失败: %s", exc)
        self._breaker = ChannelBreaker(
            threshold=_safe_int(self._cfg("channel_breaker_threshold", 3), 3),
            cooldown=_safe_int(self._cfg("channel_breaker_cooldown", 300), 300),
        )
        self._platform_targets = self._configured_targets()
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
        self._extra_sms = {}
        for extra_target in self._targets[1:]:
            extra_sm = self._new_state_machine()
            extra_sm.load(self._load_target_state(extra_target))
            self._extra_sms[extra_target] = extra_sm
        self._last_resolved_platform = {}
        self._init_probe()

    async def _web_metrics(self):
        """Prometheus 文本指标端点（text/plain）。"""
        from starlette.responses import Response

        return Response(
            self._metrics_text(),
            media_type="text/plain; version=0.0.4; charset=utf-8",
        )

    def _register_web_api(self) -> None:
        """向 AstrBot 注册视图数据/操作接口与 Prometheus 指标端点。"""
        register = getattr(self.context, "register_web_api", None)
        if not callable(register):
            return
        try:
            register(
                f"/{PLUGIN_NAME}/dashboard",
                self._web_dashboard,
                ["GET", "POST"],
                "QQ Watchdog dashboard data (GET) and actions (POST) for plugin view",
            )
            register(
                f"/{PLUGIN_NAME}/settings",
                self._web_settings,
                ["GET", "POST"],
                "QQ Watchdog plugin view settings (GET) and save (POST)",
            )
            register(
                f"/{PLUGIN_NAME}/metrics",
                self._web_metrics,
                ["GET"],
                "QQ Watchdog Prometheus metrics",
            )
        except Exception as exc:  # noqa: BLE001
            self.logger.warning("注册插件视图 Web API 失败: %s", exc)

    async def _dashboard_action(
        self, payload: dict[str, Any], username: str | None = None
    ) -> dict[str, Any]:
        """执行视图按钮操作：probe / ack / mute / test / run_cycle。"""
        action = str(payload.get("action", "") or "").strip().lower()
        target = str(payload.get("target", "") or "").strip()
        targets = list(self._targets)
        if username:
            self.logger.info(
                "视图操作 %s（user=%s, target=%s）", action, username, target
            )
        if action == "probe":
            if target and target != "all":
                if target not in targets:
                    return {
                        "ok": False,
                        "action": action,
                        "error": f"unknown target: {target}",
                    }
                tgt = target
            else:
                tgt = self._primary_target
            probed = await self._probe_once(tgt)
            if probed is None:
                return {
                    "ok": False,
                    "action": action,
                    "error": f"unknown target: {tgt}",
                }
            _sm, _probe_obj, ok, method, reason, elapsed = probed
            return {
                "ok": True,
                "action": action,
                "target": tgt,
                "online": ok,
                "method": method,
                "reason": reason,
                "elapsed_ms": round(elapsed * 1000, 1),
            }
        if action == "ack":
            if target and target != "all" and target not in targets:
                return {
                    "ok": False,
                    "action": action,
                    "error": f"unknown target: {target}",
                }
            selected = targets if (not target or target == "all") else [target]
            acked: list[str] = []
            for tgt in selected:
                sm_obj = (
                    self.sm if tgt == self._primary_target else self._extra_sms[tgt]
                )
                if sm_obj.state == WatchState.OFFLINE:
                    sm_obj.snapshot.acked = True
                    self._persist_target_state(tgt, sm_obj)
                    acked.append(tgt)
            return {"ok": True, "action": action, "acked": acked}
        if action == "mute":
            try:
                minutes = int(payload.get("minutes", 60))
            except (TypeError, ValueError):
                minutes = 60
            minutes = max(0, min(minutes, 1440 * 7))
            if target and target != "all":
                if target not in targets:
                    return {
                        "ok": False,
                        "action": action,
                        "error": f"unknown target: {target}",
                    }
                sm_obj = (
                    self.sm
                    if target == self._primary_target
                    else self._extra_sms[target]
                )
                if minutes == 0:
                    sm_obj.unmute()
                else:
                    sm_obj.mute_for(minutes)
                self._persist_target_state(target, sm_obj)
            else:
                self._apply_mute(minutes)
            return {"ok": True, "action": action, "minutes": minutes}
        if action == "test":
            title, body = await self._render_alert("test")
            await self._send_rendered("test", title, body, "test")
            return {"ok": True, "action": action}
        if action == "run_cycle":
            await self._run_probe_cycle()
            return {
                "ok": True,
                "action": action,
                "dashboard": self._dashboard_payload(),
            }
        return {"ok": False, "action": action, "error": "unknown action"}

    def _metrics_text(self) -> str:
        """生成 Prometheus 文本指标（不依赖额外库）。"""
        now = time.time()
        state_code = {"ONLINE": 0, "SUSPECT": 1, "OFFLINE": 2, "RECOVERING": 3}
        out: list[str] = []

        def emit(name: str, help_text: str, samples: list[tuple[str, Any]]) -> None:
            out.append(f"# HELP {name} {help_text}")
            out.append(f"# TYPE {name} gauge")
            for labels, value in samples:
                out.append(f"{name}{labels} {value}")

        emit(
            "astrbot_watchdog_enabled",
            "1 if monitoring is enabled, else 0",
            [("", 1 if bool(self._cfg("enabled", True)) else 0)],
        )
        states: list[tuple[str, Any]] = []
        fails: list[tuple[str, Any]] = []
        acked: list[tuple[str, Any]] = []
        flapping: list[tuple[str, Any]] = []
        offline_today: list[tuple[str, Any]] = []
        offline_secs: list[tuple[str, Any]] = []
        uptime_7d: list[tuple[str, Any]] = []
        for tgt in self._targets:
            sm_obj = self.sm if tgt == self._primary_target else self._extra_sms[tgt]
            lbl = f'{{target="{_metrics_label(tgt)}"}}'
            states.append((lbl, state_code.get(sm_obj.state.value, -1)))
            fails.append((lbl, int(sm_obj.snapshot.fail_streak or 0)))
            acked.append((lbl, 1 if sm_obj.snapshot.acked else 0))
            flapping.append((lbl, 1 if sm_obj.snapshot.flapping else 0))
            bucket = self._stats_bucket(tgt)
            days = bucket.get("days") if isinstance(bucket.get("days"), dict) else {}
            today = _sum_days(days, [_day_key(now)])
            week = _sum_days(days, [_day_key(now - i * 86400) for i in range(7)])
            offline_today.append((lbl, int(today["offline_count"])))
            offline_secs.append((lbl, round(float(today["offline_seconds"]), 3)))
            up = max(
                0.0, 100.0 * (1.0 - float(week["offline_seconds"]) / (7 * 86400.0))
            )
            uptime_7d.append((lbl, round(up, 3)))
        emit(
            "astrbot_watchdog_target_state",
            "0=ONLINE 1=SUSPECT 2=OFFLINE 3=RECOVERING",
            states,
        )
        emit("astrbot_watchdog_fail_streak", "Consecutive probe failures", fails)
        emit("astrbot_watchdog_acked", "1 if offline alert is acknowledged", acked)
        emit("astrbot_watchdog_flapping", "1 if target is flapping", flapping)
        emit("astrbot_watchdog_offline_today", "Offline events today", offline_today)
        emit(
            "astrbot_watchdog_offline_seconds_today",
            "Seconds offline today",
            offline_secs,
        )
        emit(
            "astrbot_watchdog_uptime_7d_percent",
            "Uptime percentage over last 7 days",
            uptime_7d,
        )
        emit(
            "astrbot_watchdog_undelivered",
            "Alerts waiting for resend",
            [("", len(self.store.pending_undelivered()))],
        )
        breaker = self._breaker.snapshot()
        breaker_samples: list[tuple[str, Any]] = []
        for ch_name, st in breaker.items():
            open_until = float(st.get("open_until", 0.0) or 0.0)
            breaker_samples.append(
                (
                    f'{{channel="{_metrics_label(ch_name)}"}}',
                    1 if open_until > now else 0,
                )
            )
        emit(
            "astrbot_watchdog_breaker_open",
            "1 if the channel breaker is open",
            breaker_samples,
        )
        return "\n".join(out) + "\n"

    def _dashboard_payload(self) -> dict[str, Any]:
        """汇总视图看板数据：各目标状态 / 统计 / 未送达 / 熔断 / 最近事件。"""
        now = time.time()
        targets: list[dict[str, Any]] = []
        for tgt in self._targets:
            sm_obj = self.sm if tgt == self._primary_target else self._extra_sms[tgt]
            bucket = self._stats_bucket(tgt)
            days = bucket.get("days") if isinstance(bucket.get("days"), dict) else {}
            today = _sum_days(days, [_day_key(now)])
            week = _sum_days(days, [_day_key(now - i * 86400) for i in range(7)])
            targets.append(
                {
                    "target": tgt,
                    "state": sm_obj.state.value,
                    "fail_streak": sm_obj.snapshot.fail_streak,
                    "ok_streak": sm_obj.snapshot.ok_streak,
                    "last_probe_ts": sm_obj.snapshot.last_probe_ts,
                    "last_error": sm_obj.snapshot.last_error,
                    "acked": bool(sm_obj.snapshot.acked),
                    "escalated": bool(sm_obj.snapshot.escalated),
                    "escalate_level": int(sm_obj.snapshot.escalate_level or 0),
                    "flapping": bool(sm_obj.snapshot.flapping),
                    "flap_count": int(sm_obj.snapshot.flap_count or 0),
                    "today_offline": today["offline_count"],
                    "today_offline_seconds": today["offline_seconds"],
                    "week_offline": week["offline_count"],
                    "week_offline_seconds": week["offline_seconds"],
                    "week_max_offline_seconds": week["max_offline_seconds"],
                }
            )
        events: list[dict[str, Any]] = []
        for item in self._history_events(10):
            events.append(
                {
                    "ts": item.get("ts", 0.0),
                    "target": item.get("target") or self._primary_target,
                    "state": item.get("state", ""),
                    "method": item.get("method", ""),
                    "reason": item.get("reason", ""),
                }
            )
        try:
            channels = [n.name for n in self._build_notifiers()]
        except Exception:  # noqa: BLE001
            channels = []
        return {
            "enabled": bool(self._cfg("enabled", True)),
            "targets": targets,
            "undelivered": len(self.store.pending_undelivered()),
            "breaker": self._breaker.snapshot(),
            "channels": channels,
            "events": events,
            "now": now,
        }

    @filter.command("wd_report", alias=COMMAND_ALIASES["wd_report"])
    async def cmd_report(self, event: AstrMessageEvent, days: int = 7) -> None:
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
            bucket_days = (
                bucket.get("days") if isinstance(bucket.get("days"), dict) else {}
            )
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
                worst_day = (
                    bucket_days.get(worst_key)
                    if isinstance(bucket_days.get(worst_key), dict)
                    else {}
                )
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
    async def cmd_diag(self, event: AstrMessageEvent) -> None:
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
        quiet_bad = _quiet_config_error(self._cfg("quiet_hours", ""))
        if quiet_bad:
            issues.append(t("chk_quiet_bad", locale, value=quiet_bad))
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
    async def cmd_check(self, event: AstrMessageEvent) -> None:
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
            "probe_interval": _safe_int(self._cfg("probe_interval", 30), 30),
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
            "quiet_hours": str(self._cfg("quiet_hours", "")),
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
    async def cmd_export(self, event: AstrMessageEvent) -> None:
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
    async def cmd_on(self, event: AstrMessageEvent) -> None:
        """启用监控。"""
        if not self._check_admin(event):
            yield event.plain_result(t("cmd_admin_only", await self._locale(event)))
            return
        self._set_cfg("enabled", True)
        yield event.plain_result(t("cmd_on_ok", await self._locale(event)))

    @filter.command("wd_off", alias=COMMAND_ALIASES["wd_off"])
    async def cmd_off(self, event: AstrMessageEvent) -> None:
        """停用监控。"""
        if not self._check_admin(event):
            yield event.plain_result(t("cmd_admin_only", await self._locale(event)))
            return
        self._set_cfg("enabled", False)
        yield event.plain_result(t("cmd_off_ok", await self._locale(event)))

    @filter.command("wd_help", alias=COMMAND_ALIASES["wd_help"])
    async def cmd_help(self, event: AstrMessageEvent) -> None:
        """列出命令。"""
        yield event.plain_result(
            "/wd_status /wd_probe [目标] /wd_list /wd_bind <渠道> /wd_test [渠道] "
            "/wd_mute <分钟> /wd_ack [目标|all] /wd_report [天数] /wd_diag "
            "/wd_check /wd_export /wd_resend /wd_history [条数] /wd_stats "
            "/wd_code <值> /wd_on /wd_off /wd_help\n"
            "中文命令：/看门狗状态 /看门狗探测 [目标] /看门狗列表 /看门狗绑定 <渠道> "
            "/看门狗测试 [渠道] /看门狗静默 <分钟> /看门狗确认 [目标|all] "
            "/看门狗报告 [天数] /看门狗诊断 /看门狗检查 /看门狗导出 /看门狗补发 "
            "/看门狗历史 [条数] /看门狗统计 /看门狗指纹 <值> /看门狗开启 "
            "/看门狗关闭 /看门狗帮助"
        )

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
