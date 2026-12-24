"""QQ 看门狗插件 — ConfigMixin（从 main.py 抽出的非装饰器方法，行为不变）。"""

from __future__ import annotations

import re
import time
from .probe import PlatformProbe
from .probe import ServiceProbe
from .state_machine import WatchStateMachine
from .utils import _KV_BINDINGS_KEY
from .utils import _KV_SECRET_FP_KEY
from .utils import _safe_int
from .utils import channel_label
from .utils import is_english_locale
from .utils import md5_fingerprint
from typing import Any


class ConfigMixin:
    """ConfigMixin：只承载方法，不定义 __init__；由 main.QQWatchdogPlugin 多继承。"""

    # 以下成员由 QQWatchdogPlugin.__init__ 或其他 Mixin 提供：仅作类型声明，运行期不赋值。
    _build_notifiers: Any
    _group_last_msg: Any
    _last_resolved_platform: Any
    _primary_target: Any
    _service_spec_by_label: Any
    _targets: Any
    config: Any
    context: Any
    get_kv_data: Any
    logger: Any
    put_kv_data: Any
    store: Any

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
            "wecom_enable",
            "dingtalk_enable",
            "bark_enable",
            "serverchan_enable",
            "telegram_enable",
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
                "template": str(self._cfg("webhook_template", "") or ""),
                "sign": bool(self._cfg("webhook_sign_enable", False)),
            },
            "wecom": {
                "enable": bool(self._cfg("wecom_enable", False)),
                "url": str(self._cfg("wecom_url", "")),
            },
            "dingtalk": {
                "enable": bool(self._cfg("dingtalk_enable", False)),
                "url": str(self._cfg("dingtalk_url", "")),
                "secret": str(self._cfg("dingtalk_secret", "")),
            },
            "bark": {
                "enable": bool(self._cfg("bark_enable", False)),
                "server": str(
                    self._cfg("bark_server", "https://api.day.app")
                    or "https://api.day.app"
                ),
                "key": str(self._cfg("bark_key", "")),
            },
            "serverchan": {
                "enable": bool(self._cfg("serverchan_enable", False)),
                "sendkey": str(self._cfg("serverchan_sendkey", "")),
            },
            "telegram": {
                "enable": bool(self._cfg("telegram_enable", False)),
                "token": str(self._cfg("telegram_bot_token", "")),
                "chat_id": str(self._cfg("telegram_chat_id", "")),
                "api_base": str(
                    self._cfg("telegram_api_base", "https://api.telegram.org")
                    or "https://api.telegram.org"
                ),
            },
            platform_name: platform_sub,
            # 另一个平台渠道保持关闭，供 /wd_bind 等列举时使用。
            ("webchat" if platform_name == "qq_official" else "qq_official"): {
                "enable": False,
                "umo": "",
            },
        }
        return channels

    def _channels_config_warnings(self, locale: str = "zh-CN") -> list[str]:
        """校验已启用渠道的必填参数，返回人可读的问题列表（不阻断运行）。

        locale 为英文时输出英文提示（看板英文界面用）；默认中文不影响命令输出。
        """
        en = is_english_locale(locale)
        sep = ": " if en else "："
        problems: list[str] = []

        def add(key: str, zh: str, en_text: str) -> None:
            problems.append(f"{channel_label(key, locale)}{sep}{en_text if en else zh}")

        ch = self._channels_cfg()
        email = ch.get("email", {})
        if email.get("enable"):
            if not str(email.get("smtp_host", "")).strip():
                add("email", "未填 SMTP 服务器", "SMTP server is empty")
            if not str(email.get("username", "")).strip():
                add("email", "未填邮箱账号", "email account is empty")
            if not str(email.get("password", "")).strip():
                add("email", "未填授权码", "password / auth code is empty")
            if not str(email.get("recipients", "")).strip():
                add("email", "未填收件人", "recipients is empty")
        hook = ch.get("webhook", {})
        if hook.get("enable") and not str(hook.get("url", "")).strip():
            add("webhook", "未填地址", "URL is empty")
        wecom = ch.get("wecom", {})
        if wecom.get("enable") and not str(wecom.get("url", "")).strip():
            add("wecom", "未填 Webhook 地址", "Webhook URL is empty")
        dingtalk = ch.get("dingtalk", {})
        if dingtalk.get("enable") and not str(dingtalk.get("url", "")).strip():
            add("dingtalk", "未填 Webhook 地址", "Webhook URL is empty")
        bark = ch.get("bark", {})
        if bark.get("enable") and not str(bark.get("key", "")).strip():
            add("bark", "未填设备 Key", "device key is empty")
        serverchan = ch.get("serverchan", {})
        if serverchan.get("enable") and not str(serverchan.get("sendkey", "")).strip():
            add("serverchan", "未填 SendKey", "SendKey is empty")
        telegram = ch.get("telegram", {})
        if telegram.get("enable"):
            if not str(telegram.get("token", "")).strip():
                add("telegram", "未填 Bot Token", "Bot Token is empty")
            if not str(telegram.get("chat_id", "")).strip():
                add("telegram", "未填 Chat ID", "Chat ID is empty")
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
            return ServiceProbe(spec, timeout=float(self._cfg("probe_timeout", 3) or 3))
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
            http_token=str(self._cfg("http_token", "") or ""),
            heartbeat_timeout=_safe_int(self._cfg("heartbeat_timeout", 120), 120),
            timeout=float(self._cfg("probe_timeout", 3) or 3),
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
