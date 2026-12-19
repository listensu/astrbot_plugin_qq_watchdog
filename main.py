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

from .dispatcher import dispatch
from .i18n import probe_method_label, t
from .notifiers import BaseNotifier, EmailNotifier, PlatformNotifier, WebhookNotifier
from .probe import PlatformProbe
from .state_machine import WatchStateMachine
from .store import WatchStore


PLUGIN_NAME = "astrbot_plugin_qq_watchdog"
# 官方 KV 存储（Star 继承的 PluginKVStoreMixin）中绑定记录的 key。
_KV_BINDINGS_KEY = "watchdog.bindings"
# 用户输入的敏感值只以 MD5 摘要形式存放，绝不写入原值。
_KV_SECRET_FP_KEY = "watchdog.secret_fingerprint"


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
        # 上次解析出的 (watch_target, 平台实例 ID)：仅首次或变化时输出提示，避免每轮探活刷屏。
        self._last_resolved_platform: tuple[str, str] | None = None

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

        self.sm = WatchStateMachine()
        self.sm.load(self.store.get_state())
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

    def _resolve_platform_id(self) -> str:
        """把 watch_target 解析为实际的平台实例 ID。

        AstrBot v4.30.5 支持多机器人：平台实例的 ``meta.id`` 是配置里的
        唯一 ID（如「绘梨衣」），而 ``meta.name`` 才是适配器类型
        （如 aiocqhttp）。若直接用 ``aiocqhttp`` 作为 platform_id，
        get_platform_inst 与消息心跳都匹配不上，会造成"端在线却判下线"的误报。

        解析优先级：精确命中实例 ID > 命中适配器类型名（取第一个实例）> 原值。
        """
        target = str(self._cfg("watch_target", "aiocqhttp") or "aiocqhttp")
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
                resolution = (target, pid)
                # 每轮探活/每条消息都会调用本方法：解析结果未变时不重复打日志，
                # 仅在首次解析或目标实例发生变化时提示一次。
                if self._last_resolved_platform != resolution:
                    self._last_resolved_platform = resolution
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

    def _init_probe(self) -> None:
        """按配置构造探活器。"""
        self.probe = PlatformProbe(
            context=self.context,
            platform_id=self._resolve_platform_id(),
            http_status_url=str(self._cfg("http_status_url", "")),
            heartbeat_timeout=int(self._cfg("heartbeat_timeout", 120)),
            timeout=float(self._cfg("probe_timeout", 5)),
        )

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
            "已启动监控：target=%s interval=%ss",
            self._cfg("watch_target", "aiocqhttp"),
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
        """执行一次探活 → 状态推进 → 告警。"""
        # 平台实例可能在 initialize 之后才加载完成，每轮动态解析实例 ID。
        self.probe.platform_id = self._resolve_platform_id()
        result = await self.probe.probe()
        muted = self.sm.is_muted() or _in_quiet_hours(str(self._cfg("quiet_hours", "")))
        # 下线告警视为紧急：静默时段仍可发送（可配置）。
        urgent = result is not None and not result.ok
        transition = self.sm.on_probe(
            result.ok,
            reason=result.reason,
            muted=muted,
            urgent=urgent and bool(self._cfg("quiet_urgent_exception", True)),
        )

        if transition.changed:
            self.logger.info(
                "状态 %s -> %s（%s, method=%s）",
                transition.previous.value,
                transition.state.value,
                "fail=%d" % self.sm.snapshot.fail_streak,
                result.method,
            )
        if transition.suppressed:
            self.logger.info("告警被抑制（冷却/静默）")

        # 持久化快照（每次探活都写，保证 last_probe 等字段最新）。
        self.store.set_state(self.sm.snapshot.to_dict())
        self.store.append_event(
            {
                "kind": "probe",
                "ok": result.ok,
                "method": result.method,
                "reason": result.reason,
                "state": transition.state.value,
                "changed": transition.changed,
            }
        )

        if transition.should_alert and transition.event:
            await self._emit_alert(transition.event)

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
    ) -> tuple[str, str]:
        """渲染标题与正文。event: offline / recover / test。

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
        target = str(self._cfg("watch_target", "aiocqhttp"))
        is_off = event == "offline"

        action_key = "action_offline" if is_off else "action_recover"
        title_key = "alert_title_offline" if is_off else "alert_title_recover"
        body_key = "alert_offline" if is_off else "alert_recover"
        event_text = (
            t("event_test", locale)
            if event == "test"
            else t("event_offline" if is_off else "event_recover", locale)
        )

        params = {
            "event": event_text,
            "target": target,
            "time": _now_text(),
            "reason": reason or ("—" if not is_off else "unknown"),
            "failures": failures,
            "action": t(action_key, locale),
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
        title = t(title_key, locale, target=target)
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
                    )
                )
        return result

    async def _emit_alert(self, event: str) -> None:
        """渲染并分发一条告警，记录结果；全失败时落盘未送达。"""
        title, body = await self._render_alert(
            event,
            umo=str(self._cfg("platform_umo", "") or "") or None,
            failures=self.sm.snapshot.fail_streak if event == "offline" else 0,
            reason=self.sm.snapshot.last_error,
        )
        notifiers = self._build_notifiers()
        if not notifiers:
            self.logger.warning("无可用告警渠道，告警未送达")
            self.store.append_event(
                {
                    "kind": "alert",
                    "event": event,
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
        )
        self.store.append_event(
            {
                "kind": "alert",
                "event": event,
                "delivered": result.delivered,
                "failed": result.failed,
            }
        )
        if not result.ok:
            # FR-5.3：全部失败 → 落盘未送达告警，供 P1 补发。
            self.store.add_undelivered(
                {"event": event, "title": title, "text": body, "ts": time.time()}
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

    @filter.command("wd_status")
    async def cmd_status(self, event: AstrMessageEvent) -> None:
        """查看被监控端状态、渠道健康度与最近告警。"""
        if not self._check_admin(event):
            yield event.plain_result(t("cmd_admin_only", self._locale(event)))
            return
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
        yield event.plain_result(
            t(
                "cmd_status",
                self._locale(event),
                enabled=self._cfg("enabled", True),
                target=self.probe.platform_id,
                state=self.sm.state.value,
                fail=s.fail_streak,
                ok=s.ok_streak,
                last_probe=last_probe,
                last_alert=last_alert,
                muted_until=muted,
                channels=ch_text,
                fp=self._fingerprint_short() + ("…" if self._secret_fp else ""),
            )
        )

    @filter.command("wd_probe")
    async def cmd_probe(self, event: AstrMessageEvent) -> None:
        """立即执行一次真实探活并输出结果。

        纯诊断命令：不推进状态机、不写盘、不触发告警，避免手动探测
        干扰后台周期的连续失败计数或误触发掉线通知。
        """
        if not self._check_admin(event):
            yield event.plain_result(t("cmd_admin_only", self._locale(event)))
            return
        locale = self._locale(event)
        # 与后台周期一致，先动态解析实际平台实例 ID。
        self.probe.platform_id = self._resolve_platform_id()
        started = time.perf_counter()
        try:
            result = await self.probe.probe()
            ok = bool(result.ok)
            method = result.method
            reason = (result.reason or "").strip() or "—"
        except Exception as exc:  # noqa: BLE001 - 探测异常也要给出可读输出
            ok, method = False, "none"
            reason = f"{type(exc).__name__}: {exc}"
        elapsed = time.perf_counter() - started

        s = self.sm.snapshot
        yield event.plain_result(
            t(
                "cmd_probe",
                locale,
                result=t("cmd_probe_ok" if ok else "cmd_probe_fail", locale),
                method=probe_method_label(method, locale),
                elapsed=f"{elapsed:.2f}",
                reason=reason,
                state=self.sm.state.value,
                fail=s.fail_streak,
                ok=s.ok_streak,
                target=self.probe.platform_id,
                channels=self._channels_health_text(),
                note=t("cmd_probe_note", locale),
            )
        )

    @filter.command("wd_bind")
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

    @filter.command("wd_test")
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

    @filter.command("wd_mute")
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

    @filter.command("wd_code")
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

    @filter.command("wd_on")
    async def cmd_on(self, event: AstrMessageEvent) -> None:
        """启用监控。"""
        if not self._check_admin(event):
            yield event.plain_result(t("cmd_admin_only", self._locale(event)))
            return
        self._set_cfg("enabled", True)
        yield event.plain_result(t("cmd_on_ok", self._locale(event)))

    @filter.command("wd_off")
    async def cmd_off(self, event: AstrMessageEvent) -> None:
        """停用监控。"""
        if not self._check_admin(event):
            yield event.plain_result(t("cmd_admin_only", self._locale(event)))
            return
        self._set_cfg("enabled", False)
        yield event.plain_result(t("cmd_off_ok", self._locale(event)))

    @filter.command("wd_help")
    async def cmd_help(self, event: AstrMessageEvent) -> None:
        """列出命令。"""
        yield event.plain_result(
            "/wd_status /wd_probe /wd_bind <渠道> /wd_test [渠道] /wd_mute <分钟> "
            "/wd_code <值> /wd_on /wd_off /wd_help"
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
