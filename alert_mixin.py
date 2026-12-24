"""QQ 看门狗插件 — AlertMixin（从 main.py 抽出的非装饰器方法，行为不变）。"""

from __future__ import annotations

import time
from .dispatcher import dispatch
from .i18n import format_duration
from .i18n import t
from .notifiers import BaseNotifier
from .notifiers import BarkNotifier
from .notifiers import DingTalkNotifier
from .notifiers import EmailNotifier
from .notifiers import PlatformNotifier
from .notifiers import ServerChanNotifier
from .notifiers import TelegramNotifier
from .notifiers import WebhookNotifier
from .notifiers import WeComNotifier
from .state_machine import WatchStateMachine
from .utils import _day_key
from .utils import _now_text
from .utils import _safe_int
from .utils import _sum_days
from .utils import is_english_locale
from datetime import datetime
from typing import Any


class AlertMixin:
    """AlertMixin：只承载方法，不定义 __init__；由 main.QQWatchdogPlugin 多继承。"""

    # 以下成员由 QQWatchdogPlugin.__init__ 或其他 Mixin 提供：仅作类型声明，运行期不赋值。
    _bindings: Any
    _breaker: Any
    _cfg: Any
    _channels_cfg: Any
    _conf_schema: Any
    _offline_duration_seconds: Any
    _primary_target: Any
    _stats_bucket: Any
    _targets: Any
    _warn_if_session_binding_stale: Any
    context: Any
    logger: Any
    sm: Any
    store: Any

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

    async def _render_weekly_summary(
        self, now: datetime | None = None
    ) -> tuple[str, str]:
        """渲染周报：近 7 天与近 30 天可用率 / 掉线次数 / 离线时长。"""
        now = now or datetime.now()
        now_ts = now.timestamp()
        umo = str(self._cfg("platform_umo", "") or "") or None
        locale = await self._get_locale_for(umo)
        title = t("weekly_title", locale, date=now.strftime("%Y-%m-%d"))
        week_keys = [_day_key(now_ts - 86400 * (i + 1)) for i in range(7)]
        month_keys = [_day_key(now_ts - 86400 * (i + 1)) for i in range(30)]
        lines: list[str] = []
        for tgt in self._targets:
            bucket = self._stats_bucket(tgt)
            days = bucket.get("days") if isinstance(bucket.get("days"), dict) else {}
            wk = _sum_days(days, week_keys)
            mo = _sum_days(days, month_keys)
            up7 = max(0.0, 100.0 * (1.0 - float(wk["offline_seconds"]) / (7 * 86400.0)))
            up30 = max(
                0.0,
                100.0 * (1.0 - float(mo["offline_seconds"]) / (30 * 86400.0)),
            )
            lines.append(
                t(
                    "cmd_weekly_line",
                    locale,
                    target=tgt,
                    uptime7=f"{up7:.2f}",
                    offline7=wk["offline_count"],
                    offline_time7=(
                        format_duration(wk["offline_seconds"], locale)
                        if wk["offline_seconds"] > 0
                        else "—"
                    ),
                    uptime30=f"{up30:.2f}",
                )
            )
        body = "\n".join(lines) if lines else t("cmd_weekly_none", locale)
        return title, body

    def _cause_label(self, code: str, locale: str = "zh-CN") -> str:
        """把 offline_cause 代码转为当前语言的说明。"""
        code = str(code or "")
        if code == "target_only":
            key = "cause_target_only"
        elif code == "host_network":
            key = "cause_host_network"
        elif not bool(self._cfg("connectivity_check_enable", True)):
            key = "cause_disabled"
        else:
            key = "cause_unknown"
        return t(key, locale)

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
        cause: str = "",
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
            "cause": self._cause_label(cause, locale) if is_off else "—",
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
        if event == "test":
            template_key = "alert_template"
        custom = self._resolve_template(template_key, locale)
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

    def _resolve_template(self, key: str, locale: str) -> str:
        """读取自定义通知模板；英文界面下把仍等于 schema 中文默认值的模板视为未自定义。

        `_conf_schema.json` 中 `alert_template`/`recover_template` 的默认值是中文正文。
        AstrBot 读取配置时会带出默认值，若英文界面直接使用会输出中文模板；因此当
        配置值与 schema 默认值完全一致时回退内置英文模板。用户改过的自定义模板
        （即使仍是中文）会原样保留，不擅自改写用户内容。
        """
        raw = str(self._cfg(key, "") or "")
        if not raw or not is_english_locale(locale):
            return raw
        getter = getattr(self, "_conf_schema", None)
        if not callable(getter):
            return raw
        try:
            meta = getter().get(key)
        except Exception:  # noqa: BLE001 - 读取 schema 失败按自定义模板处理
            return raw
        default = meta.get("default") if isinstance(meta, dict) else None
        if isinstance(default, str) and raw == default:
            return ""
        return raw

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
            if channel_filter:
                # 过滤：单渠道测试只构造目标渠道；"platform" 匹配已展开的平台渠道
                # （qq_official / webchat），不能直接与字面量比较，否则会放行全部渠道。
                if channel_filter == "platform":
                    if name not in ("qq_official", "webchat"):
                        continue
                elif channel_filter != name:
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
                        template=str(
                            sub.get("webhook_template", sub.get("template", "")) or ""
                        ),
                        sign=bool(
                            sub.get("webhook_sign_enable", sub.get("sign", False))
                        ),
                    )
                )
            elif name == "wecom":
                url = str(sub.get("url", "")).strip()
                if not url:
                    self.logger.warning(
                        "企业微信渠道已启用但未填 Webhook 地址，跳过发送"
                    )
                    continue
                result.append(WeComNotifier(url=url))
            elif name == "dingtalk":
                url = str(sub.get("url", "")).strip()
                if not url:
                    self.logger.warning("钉钉渠道已启用但未填 Webhook 地址，跳过发送")
                    continue
                result.append(
                    DingTalkNotifier(
                        url=url,
                        secret=str(sub.get("secret", "")),
                    )
                )
            elif name == "bark":
                key = str(sub.get("key", "")).strip()
                if not key:
                    self.logger.warning("Bark 渠道已启用但未填设备 Key，跳过发送")
                    continue
                result.append(
                    BarkNotifier(
                        key=key,
                        server=str(sub.get("server", "") or "https://api.day.app"),
                    )
                )
            elif name == "serverchan":
                sendkey = str(sub.get("sendkey", "")).strip()
                if not sendkey:
                    self.logger.warning("Server酱渠道已启用但未填 SendKey，跳过发送")
                    continue
                result.append(ServerChanNotifier(sendkey=sendkey))
            elif name == "telegram":
                token = str(sub.get("token", "")).strip()
                chat_id = str(sub.get("chat_id", "")).strip()
                missing_tg = [
                    label
                    for label, val in (("Bot Token", token), ("Chat ID", chat_id))
                    if not val
                ]
                if missing_tg:
                    self.logger.warning(
                        "Telegram 渠道已启用但缺少参数(%s)，跳过发送",
                        "、".join(missing_tg),
                    )
                    continue
                result.append(
                    TelegramNotifier(
                        bot_token=token,
                        chat_id=chat_id,
                        api_base=str(
                            sub.get("api_base", "") or "https://api.telegram.org"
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
            cause=str(sm.snapshot.offline_cause or ""),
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
                        cause=self._cause_label(
                            str(sm.snapshot.offline_cause or ""), locale
                        ),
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
