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
import time
from datetime import datetime
from typing import Any

from astrbot.api import AstrBotConfig
from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star, StarTools

from .dispatcher import ChannelBreaker, dispatch
from .i18n import format_duration, probe_method_label, t
from .notifiers import BaseNotifier, EmailNotifier, PlatformNotifier, WebhookNotifier
from .probe import PlatformProbe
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

    支持 "23:00-07:00"（跨午夜）与 "01:00-02:30"。格式非法时返回 False。
    """
    quiet = (quiet or "").strip()
    if not quiet or "-" not in quiet:
        return False
    try:
        start_s, end_s = [x.strip() for x in quiet.split("-", 1)]
        sh, sm = (int(x) for x in start_s.split(":"))
        eh, em = (int(x) for x in end_s.split(":"))
        if not (0 <= sh <= 23 and 0 <= eh <= 23 and 0 <= sm <= 59 and 0 <= em <= 59):
            return False
    except (ValueError, AttributeError):
        return False

    now = now or datetime.now()
    cur = now.hour * 60 + now.minute
    start = sh * 60 + sm
    end = eh * 60 + em
    if start == end:
        return False
    if start < end:
        return start <= cur < end
    # 跨午夜，如 23:00-07:00
    return cur >= start or cur < end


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
        # 监控目标：watch_targets 非空时覆盖 watch_target；首项为主目标（self.sm/self.probe）。
        self._targets = self._configured_targets()
        self._primary_target = self._targets[0]
        self.sm = self._new_state_machine()
        self.sm.load(self._load_target_state(self._primary_target))
        self._extra_sms: dict[str, WatchStateMachine] = {}
        for extra_target in self._targets[1:]:
            extra_sm = self._new_state_machine()
            extra_sm.load(self._load_target_state(extra_target))
            self._extra_sms[extra_target] = extra_sm
        self._extra_probes: dict[str, PlatformProbe] = {}
        self.probe = None  # type: ignore[assignment]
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

    def _make_probe(self, platform_id: str) -> PlatformProbe:
        return PlatformProbe(
            context=self.context,
            platform_id=platform_id,
            http_status_url=str(self._cfg("http_status_url", "")),
            heartbeat_timeout=int(self._cfg("heartbeat_timeout", 120)),
            timeout=float(self._cfg("probe_timeout", 5)),
        )

    def _init_probe(self) -> None:
        """按配置构造探活器（主目标 + 附加目标）。"""
        self.probe = self._make_probe(self._resolve_platform_id(self._primary_target))
        self._extra_probes = {
            target: self._make_probe(self._resolve_platform_id(target))
            for target in self._targets[1:]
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
        recovered = await self._run_target_cycle(
            self._primary_target, self.sm, self.probe
        )
        for target, sm in self._extra_sms.items():
            probe = self._extra_probes.get(target)
            if probe is None:
                continue
            try:
                recovered = await self._run_target_cycle(target, sm, probe) or recovered
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - 单目标异常不影响其他目标
                self.logger.error(
                    "目标 %s 探活周期异常: %s: %s", target, type(exc).__name__, exc
                )
        # 恢复时优先补发此前未送达的告警；其余周期按退避节奏重试。
        await self._flush_undelivered(force=recovered)

    async def _run_target_cycle(
        self, target: str, sm: WatchStateMachine, probe: PlatformProbe
    ) -> bool:
        """对单个目标执行一次探活 → 状态推进 → 告警；返回本次是否确认恢复。"""
        # 平台实例可能在 initialize 之后才加载完成，每轮动态解析实例 ID。
        probe.platform_id = self._resolve_platform_id(target)
        result = await probe.probe()
        muted = sm.is_muted() or _in_quiet_hours(str(self._cfg("quiet_hours", "")))
        # 下线告警视为紧急：静默时段仍可发送（可配置）。
        urgent = result is not None and not result.ok
        prev_last_alert = float(sm.snapshot.last_alert_ts or 0.0)
        prev_alert_count = int(sm.snapshot.alert_count or 0)
        transition = sm.on_probe(
            result.ok,
            reason=result.reason,
            muted=muted,
            urgent=urgent and bool(self._cfg("quiet_urgent_exception", True)),
        )
        now = time.time()
        event_duration = self._record_transition_stats(transition, sm, target)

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

        # 持续离线（探活前已是 OFFLINE）：是否重发交给 repeat_alert_interval 策略，
        # 回滚状态机冷却到期时记账的 last_alert_ts/alert_count，避免“没发送却算最近告警”。
        continued_offline = (
            transition.previous == WatchState.OFFLINE and sm.state == WatchState.OFFLINE
        )
        alert_event = transition.event if transition.should_alert else None
        if alert_event and continued_offline:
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

        if alert_event:
            await self._emit_alert(alert_event, target=target, sm=sm)
        elif continued_offline and self._repeat_alert_due(now, muted, sm):
            await self._emit_alert("repeat", target=target, sm=sm)
            sm.snapshot.last_alert_ts = time.time()
            sm.snapshot.alert_count += 1
            self._persist_target_state(target, sm)

        return transition.event == "recover"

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
        if muted or sm.state != WatchState.OFFLINE:
            return False
        try:
            interval = int(self._cfg("repeat_alert_interval", 0) or 0)
        except (TypeError, ValueError):
            interval = 0
        if interval <= 0:
            return False
        last = float(sm.snapshot.last_alert_ts or 0.0)
        return last > 0 and (now - last) >= interval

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
        is_off = event in ("offline", "repeat")

        if event == "repeat":
            action_key, title_key, body_key = (
                "action_offline",
                "alert_title_repeat",
                "alert_repeat",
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
        }

        # WebUI 自定义模板优先；非法占位符由 i18n.t 兜底。
        custom = (
            self._cfg("alert_template", "")
            if is_off
            else self._cfg("recover_template", "")
        )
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

    async def _emit_alert(
        self,
        event: str,
        *,
        target: str | None = None,
        sm: WatchStateMachine | None = None,
    ) -> None:
        """渲染并分发一条告警，记录结果；全失败时落盘未送达。"""
        target_label = target or self._primary_target
        sm = sm or self.sm
        title, body = await self._render_alert(
            event,
            umo=str(self._cfg("platform_umo", "") or "") or None,
            failures=(sm.snapshot.fail_streak if event in ("offline", "repeat") else 0),
            reason=sm.snapshot.last_error,
            duration=self._offline_duration_seconds(sm),
            target=target_label,
        )
        notifiers = self._build_notifiers()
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
        """记录最近消息时间，供心跳兜底。不打断消息处理（无 yield）。"""
        try:
            if event.get_platform_id() == self._resolve_platform_id():
                self.probe.note_message()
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

    @filter.command("wd_status", alias=COMMAND_ALIASES["wd_status"])
    async def cmd_status(self, event: AstrMessageEvent) -> None:
        """查看被监控端状态、渠道健康度与最近告警。"""
        if not self._check_admin(event):
            yield event.plain_result(t("cmd_admin_only", self._locale(event)))
            return
        locale = self._locale(event)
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
            yield event.plain_result(t("cmd_admin_only", self._locale(event)))
            return
        locale = self._locale(event)
        name = (target or "").strip()
        if name and name != self._primary_target:
            if name not in self._extra_sms:
                yield event.plain_result(
                    t(
                        "cmd_probe_unknown_target",
                        locale,
                        target=name,
                        targets=", ".join(self._targets) or "none",
                    )
                )
                return
            sm_obj = self._extra_sms[name]
            probe_obj = self._extra_probes[name]
            target_label = name
        else:
            sm_obj = self.sm
            probe_obj = self.probe
            target_label = self._primary_target
        # 与后台周期一致，先动态解析实际平台实例 ID。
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
        elapsed = time.perf_counter() - started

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
            yield event.plain_result(t("cmd_admin_only", self._locale(event)))
            return
        channel = (channel or "").strip()
        if not channel:
            yield event.plain_result(t("cmd_usage_bind", self._locale(event)))
            return
        ch_cfg = self._channels_cfg()
        if channel not in ch_cfg:
            yield event.plain_result(
                t(
                    "cmd_bind_unknown",
                    self._locale(event),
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
        yield event.plain_result(t("cmd_bind_ok", self._locale(event), channel=channel))

    @filter.command("wd_test", alias=COMMAND_ALIASES["wd_test"])
    async def cmd_test(self, event: AstrMessageEvent, channel: str = "") -> None:
        """向指定渠道（或全部）发送测试告警。"""
        if not self._check_admin(event):
            yield event.plain_result(t("cmd_admin_only", self._locale(event)))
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
                t("cmd_test_no_channel", self._locale(event)) + "（" + hint + "）"
            )
            return
        yield event.plain_result(
            t(
                "cmd_test_start",
                self._locale(event),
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
                self._locale(event),
                channels=", ".join(result.delivered),
            )
        else:
            msg = t("all_channels_failed", self._locale(event))
        yield event.plain_result(t("cmd_test_result", self._locale(event), result=msg))

    @filter.command("wd_mute", alias=COMMAND_ALIASES["wd_mute"])
    async def cmd_mute(self, event: AstrMessageEvent, minutes: int = 0) -> None:
        """临时静默 N 分钟（0 表示取消静默）。"""
        if not self._check_admin(event):
            yield event.plain_result(t("cmd_admin_only", self._locale(event)))
            return
        if minutes < 0:
            yield event.plain_result(t("cmd_mute_bad", self._locale(event)))
            return
        if minutes == 0:
            self.sm.unmute()
        else:
            self.sm.mute_for(minutes)
        self.store.set_state(self.sm.snapshot.to_dict())
        yield event.plain_result(
            t("cmd_mute_ok", self._locale(event), minutes=minutes)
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
            yield event.plain_result(t("cmd_admin_only", self._locale(event)))
            return
        locale = self._locale(event)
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
            yield event.plain_result(t("cmd_admin_only", self._locale(event)))
            return
        locale = self._locale(event)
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
            yield event.plain_result(t("cmd_admin_only", self._locale(event)))
            return
        locale = self._locale(event)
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
            yield event.plain_result(t("cmd_admin_only", self._locale(event)))
            return
        locale = self._locale(event)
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
            yield event.plain_result(t("cmd_admin_only", self._locale(event)))
            return
        locale = self._locale(event)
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

    @filter.command("wd_on", alias=COMMAND_ALIASES["wd_on"])
    async def cmd_on(self, event: AstrMessageEvent) -> None:
        """启用监控。"""
        if not self._check_admin(event):
            yield event.plain_result(t("cmd_admin_only", self._locale(event)))
            return
        self._set_cfg("enabled", True)
        yield event.plain_result(t("cmd_on_ok", self._locale(event)))

    @filter.command("wd_off", alias=COMMAND_ALIASES["wd_off"])
    async def cmd_off(self, event: AstrMessageEvent) -> None:
        """停用监控。"""
        if not self._check_admin(event):
            yield event.plain_result(t("cmd_admin_only", self._locale(event)))
            return
        self._set_cfg("enabled", False)
        yield event.plain_result(t("cmd_off_ok", self._locale(event)))

    @filter.command("wd_help", alias=COMMAND_ALIASES["wd_help"])
    async def cmd_help(self, event: AstrMessageEvent) -> None:
        """列出命令。"""
        yield event.plain_result(
            "/wd_status /wd_probe [目标] /wd_list /wd_bind <渠道> /wd_test [渠道] "
            "/wd_mute <分钟> /wd_resend /wd_history [条数] /wd_stats /wd_code <值> "
            "/wd_on /wd_off /wd_help\n"
            "中文命令：/看门狗状态 /看门狗探测 [目标] /看门狗列表 /看门狗绑定 <渠道> "
            "/看门狗测试 [渠道] /看门狗静默 <分钟> /看门狗补发 /看门狗历史 [条数] "
            "/看门狗统计 /看门狗指纹 <值> /看门狗开启 /看门狗关闭 /看门狗帮助"
        )

    # ------------------------------------------------------------------
    def _locale(self, event: AstrMessageEvent) -> str:
        """获取会话语言用于命令回复。

        Context.get_locale 是 async，而命令回复是同步拼装；这里用于命令文本，
        语言非核心功能，因此不在此处 await：若返回协程则安全关闭并回退 zh-CN。
        告警正文的语言由 async 的 _render_alert 正确 await 获取。
        """
        try:
            get_locale = getattr(self.context, "get_locale", None)
            if callable(get_locale):
                result = get_locale(event.unified_msg_origin)
                # 协程未 await 会产生 RuntimeWarning，显式关闭它。
                if hasattr(result, "close") and callable(result.close):
                    result.close()
        except Exception:  # noqa: BLE001
            pass
        return "zh-CN"


# 框架按模块中的 Star 子类自动注册，无需显式 register。
