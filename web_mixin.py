"""QQ 看门狗插件 — WebMixin（从 main.py 抽出的非装饰器方法，行为不变）。"""

from __future__ import annotations

import json
import re
import time
from .dispatcher import ChannelBreaker
from .dispatcher import dispatch
from .probe import detect_onebot_http_api, parse_service_targets
from .state_machine import WatchState
from .utils import CHANNEL_CATALOG
from .utils import PLUGIN_NAME
from .utils import _day_key
from .utils import _metrics_label
from .utils import _safe_int
from .utils import _sum_days
from .utils import channel_label
from .utils import is_english_locale
from .utils import normalize_channel_name
from .utils import prune_channel_tests
from datetime import datetime
from pathlib import Path
from typing import Any


def _normalize_locale(raw: Any) -> str:
    """把前端/请求带来的 locale 归一化为插件支持的两种：en-US / zh-CN。"""
    text = str(raw or "").strip().lower().replace("_", "-")
    return "en-US" if text.startswith("en") else "zh-CN"


def _request_query_locale(request_obj: Any) -> str:
    """从 GET 查询串读取 locale（读取失败按中文处理）。"""
    try:
        query = getattr(request_obj, "query", None)
        if query is not None:
            value = query.get("locale")
            if value:
                return str(value)
    except Exception:  # noqa: BLE001
        pass
    return "zh-CN"


SETTINGS_EXPORT_KIND = "astrbot-plugin-watchdog-settings"
SETTINGS_EXPORT_VERSION = 1


class WebMixin:
    """WebMixin：只承载方法，不定义 __init__；由 main.QQWatchdogPlugin 多继承。"""

    # 以下成员由 QQWatchdogPlugin.__init__ 或其他 Mixin 提供：仅作类型声明，运行期不赋值。
    _apply_mute: Any
    _balance_payload: Any
    _build_notifiers: Any
    _cfg: Any
    _channel_test_results: Any
    _channels_cfg: Any
    _channels_config_warnings: Any
    _configured_targets: Any
    _history_events: Any
    _init_probe: Any
    _load_secret_fingerprint: Any
    _load_target_state: Any
    _maintenance_now: Any
    _new_state_machine: Any
    _persist_target_state: Any
    _probe_once: Any
    _refresh_balance: Any
    _refresh_usage: Any
    _render_alert: Any
    _run_probe_cycle: Any
    _send_rendered: Any
    _stats_bucket: Any
    _group_watcher: Any
    _targets: Any
    sm: Any
    _primary_target: Any
    _extra_sms: Any
    _last_resolved_platform: Any
    _usage_payload: Any
    config: Any
    context: Any
    logger: Any
    store: Any

    async def _web_dashboard(self):
        """插件可视化视图接口：GET 返回看板数据；POST 执行操作。"""
        from astrbot.api.web import json_response, request

        if str(getattr(request, "method", "GET")).upper() == "POST":
            payload = await request.json(default={})
            if not isinstance(payload, dict):
                payload = {}
            return json_response(
                await self._dashboard_action(
                    payload,
                    username=getattr(request, "username", None),
                    locale=_normalize_locale(payload.get("locale")),
                )
            )
        return json_response(
            self._dashboard_payload(_normalize_locale(_request_query_locale(request)))
        )

    async def _web_settings(self):
        """插件视图设置接口：GET 返回 schema 与当前值；POST 保存设置。"""
        from astrbot.api.web import json_response, request

        if str(getattr(request, "method", "GET")).upper() == "POST":
            payload = await request.json(default={})
            if not isinstance(payload, dict):
                payload = {}
            locale = _normalize_locale(payload.get("locale"))
            settings = payload.get("settings")
            if not isinstance(settings, dict):
                return json_response(
                    {
                        "ok": False,
                        "error": "invalid settings payload"
                        if is_english_locale(locale)
                        else "设置数据格式错误",
                    }
                )
            return json_response(
                await self._save_settings(
                    settings,
                    username=getattr(request, "username", None),
                    locale=locale,
                )
            )
        return json_response(
            self._settings_payload(_normalize_locale(_request_query_locale(request)))
        )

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

    def _settings_i18n(self, locale: str = "zh-CN") -> dict[str, Any]:
        """读取插件配置文案（用于设置页展示）；英文缺失时回退中文。"""
        base = Path(__file__).parent / ".astrbot-plugin" / "i18n"
        names = (
            ("en-US.json", "zh-CN.json")
            if is_english_locale(locale)
            else ("zh-CN.json",)
        )
        for name in names:
            try:
                data = json.loads((base / name).read_text(encoding="utf-8-sig"))
            except Exception:  # noqa: BLE001 - 文案缺失时回退 schema 原文
                continue
            cfg = data.get("config") if isinstance(data, dict) else None
            if isinstance(cfg, dict) and cfg:
                return cfg
        return {}

    def _settings_payload(self, locale: str = "zh-CN") -> dict[str, Any]:
        """构造设置页数据：字段定义（含本地化文案/条件/选项）+ 当前值。

        敏感字段（邮箱授权码、Webhook 密钥等）不回传明文，只返回是否已设置；
        前端留空时不提交，后端保存时也会跳过空值。
        """
        schema = self._conf_schema()
        i18n = self._settings_i18n(locale)
        items: dict[str, dict[str, Any]] = {}
        values: dict[str, Any] = {}
        secret_set: dict[str, bool] = {}
        for key, meta in schema.items():
            if not isinstance(meta, dict) or "type" not in meta:
                continue
            raw_text = i18n.get(key)
            text: dict[str, Any] = raw_text if isinstance(raw_text, dict) else {}
            desc = text.get("description")
            hint = text.get("hint")
            raw_labels = text.get("labels")
            labels = raw_labels if isinstance(raw_labels, list) else None
            meta_labels = meta.get("labels")
            if labels is None and isinstance(meta_labels, list):
                labels = meta_labels
            item: dict[str, Any] = {
                "type": str(meta.get("type") or "string"),
                "description": str(desc or meta.get("description") or key),
                "hint": str(hint if hint is not None else meta.get("hint") or ""),
                "secret": bool(meta.get("secret")),
            }
            for opt in ("default", "options", "condition"):
                if meta.get(opt) is not None:
                    item[opt] = meta.get(opt)
            placeholder = (
                text.get("placeholder")
                if text.get("placeholder") is not None
                else meta.get("placeholder")
            )
            if placeholder is not None:
                item["placeholder"] = placeholder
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
        self,
        settings: dict[str, Any],
        username: str | None = None,
        locale: str = "zh-CN",
    ) -> dict[str, Any]:
        """校验并保存设置页提交的配置，随后重建运行期对象使其立即生效。"""
        schema = self._conf_schema()
        en = is_english_locale(locale)

        def msg(zh: str, en_text: str) -> str:
            return en_text if en else zh

        if not isinstance(settings, dict):
            return {
                "ok": False,
                "error": msg("设置数据格式错误", "invalid settings payload"),
            }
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
                    return {
                        "ok": False,
                        "error": msg(
                            f"配置项 {key} 需要数字",
                            f"setting {key} must be a number",
                        ),
                    }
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
                    return {
                        "ok": False,
                        "error": msg(
                            f"配置项 {key} 需要列表",
                            f"setting {key} must be a list",
                        ),
                    }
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
                                "error": msg(
                                    f"配置项 {key} 包含不支持的选项: {', '.join(bad)}"
                                    f"（可选值：{', '.join(options_s)}）",
                                    f"setting {key} contains unsupported options: "
                                    f"{', '.join(bad)} (allowed: {', '.join(options_s)})",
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
                            "error": msg(
                                f"配置项 {key} 的值无效: {val}",
                                f"invalid value for setting {key}: {val}",
                            ),
                        }
            updated[key] = val
        if not updated:
            return {
                "ok": False,
                "error": msg("没有可保存的设置项", "no valid settings"),
            }
        try:
            for key, val in updated.items():
                self.config[key] = val
            save = getattr(self.config, "save_config", None)
            if callable(save):
                save()
        except Exception as exc:  # noqa: BLE001
            self.logger.warning("保存设置失败: %s", exc)
            return {
                "ok": False,
                "error": (
                    f"failed to save configuration: {exc}"
                    if en
                    else f"保存配置失败: {exc}"
                ),
            }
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
            "settings": self._settings_payload(locale),
            "dashboard": self._dashboard_payload(locale),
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
        # 配置（地址 / Token / 群号）可能变化，群事件巡检器下次按新配置重建。
        self._group_watcher = None
        # 余额相关配置（开关/周期/自定义源）可能变化，清空缓存时间让下轮立即刷新。
        on_balance = getattr(self, "_on_balance_config_changed", None)
        if callable(on_balance):
            try:
                on_balance()
            except Exception as exc:  # noqa: BLE001 - 余额刷新异常不影响配置保存
                self.logger.warning("重置模型余额缓存失败: %s", exc)
        # 用量相关配置（开关/推送时间）可能变化，清空缓存时间让下次立即查询。
        on_usage = getattr(self, "_on_usage_config_changed", None)
        if callable(on_usage):
            try:
                on_usage()
            except Exception as exc:  # noqa: BLE001 - 用量刷新异常不影响配置保存
                self.logger.warning("重置 Token 用量缓存失败: %s", exc)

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
                "Watchdog dashboard data (GET) and actions (POST) for plugin view",
            )
            register(
                f"/{PLUGIN_NAME}/settings",
                self._web_settings,
                ["GET", "POST"],
                "Watchdog plugin view settings (GET) and save (POST)",
            )
            register(
                f"/{PLUGIN_NAME}/metrics",
                self._web_metrics,
                ["GET"],
                "Watchdog Prometheus metrics",
            )
        except Exception as exc:  # noqa: BLE001
            self.logger.warning("注册插件视图 Web API 失败: %s", exc)

    def _export_settings_payload(self) -> dict[str, Any]:
        """构造设置备份内容：全部非敏感字段 + 被排除的敏感字段名（不含明文密钥）。"""
        schema = self._conf_schema()
        values: dict[str, Any] = {}
        excluded: list[str] = []
        for key, meta in schema.items():
            if not isinstance(meta, dict) or "type" not in meta:
                continue
            if bool(meta.get("secret")):
                excluded.append(key)
                continue
            values[key] = self._cfg(key, meta.get("default"))
        now = time.time()
        return {
            "plugin": PLUGIN_NAME,
            "kind": SETTINGS_EXPORT_KIND,
            "version": SETTINGS_EXPORT_VERSION,
            "exported_at": now,
            "exported_at_text": datetime.fromtimestamp(now).strftime(
                "%Y-%m-%d %H:%M:%S"
            ),
            "excluded_secret_keys": sorted(excluded),
            "settings": values,
        }

    def _extract_import_settings(self, payload: dict[str, Any]) -> dict[str, Any]:
        """从导入请求里提取可保存的配置项（兼容整份导出文件或纯 settings 对象）。

        只保留 schema 中存在的字段；敏感字段仅在明确填写非空字符串时接受，
        留空/缺失表示保持服务器现有密钥不变（导出文件本身不含密钥）。
        """
        raw = payload.get("settings")
        if not isinstance(raw, dict):
            raw = payload.get("export")
        if not isinstance(raw, dict):
            return {}
        if isinstance(raw.get("settings"), dict) and any(
            marker in raw for marker in ("kind", "plugin", "version")
        ):
            raw = raw["settings"]
        schema = self._conf_schema()
        result: dict[str, Any] = {}
        for key, meta in schema.items():
            if not isinstance(meta, dict) or "type" not in meta:
                continue
            if key not in raw:
                continue
            value = raw[key]
            if bool(meta.get("secret")):
                if isinstance(value, str) and value.strip():
                    result[key] = value
                continue
            if value is None:
                continue
            result[key] = value
        return result

    async def _dashboard_action(
        self,
        payload: dict[str, Any],
        username: str | None = None,
        locale: str = "zh-CN",
    ) -> dict[str, Any]:
        """执行视图按钮操作：probe / ack / mute / test / run_cycle / detect_http 等。"""
        en = is_english_locale(locale)
        action = str(payload.get("action", "") or "").strip().lower()
        target = str(payload.get("target", "") or "").strip()
        targets = list(self._targets)
        if username:
            self.logger.info(
                "视图操作 %s（user=%s, target=%s）", action, username, target
            )
        if action == "export_settings":
            try:
                data = self._export_settings_payload()
            except Exception as exc:  # noqa: BLE001 - 导出失败返回错误给前端
                return {
                    "ok": False,
                    "action": action,
                    "error": (f"export failed: {exc}" if en else f"导出失败：{exc}"),
                }
            return {
                "ok": True,
                "action": action,
                "export": data,
                "excluded_secret_keys": data["excluded_secret_keys"],
            }
        if action == "import_settings":
            incoming = self._extract_import_settings(payload)
            if not incoming:
                return {
                    "ok": False,
                    "action": action,
                    "error": (
                        "invalid import data: no matching settings found"
                        if en
                        else "导入内容格式错误：没有可导入的设置项"
                    ),
                }
            result = await self._save_settings(
                incoming, username=username, locale=locale
            )
            result["action"] = action
            result["imported_keys"] = sorted(incoming)
            return result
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
        if action == "test_channel":
            channel = normalize_channel_name(str(payload.get("channel", "") or ""))
            known = {key for key, _label in CHANNEL_CATALOG}
            if channel not in known:
                return {
                    "ok": False,
                    "action": action,
                    "error": f"unknown channel: {channel}",
                }
            notifiers = self._build_notifiers(channel)
            if not notifiers:
                label = channel_label(channel, locale)
                sep = ": " if en else "："
                related = [
                    item
                    for item in self._channels_config_warnings(locale)
                    if item.startswith(label + sep)
                ]
                hint = (
                    ("；" if not en else "; ").join(related)
                    if related
                    else (
                        "channel disabled or configuration incomplete"
                        if en
                        else "该渠道未启用或配置不完整"
                    )
                )
                return {
                    "ok": False,
                    "action": action,
                    "channel": channel,
                    "error": hint,
                }
            title, body = await self._render_alert("test")
            dispatch_result = await dispatch(
                notifiers, title, body, mode="parallel", retries=0
            )
            ok = dispatch_result.ok
            self._channel_test_results[channel] = {
                "ts": time.time(),
                "ok": ok,
                "delivered": list(dispatch_result.delivered),
                "failed": list(dispatch_result.failed),
            }
            try:
                self._channel_test_results = prune_channel_tests(
                    self._channel_test_results,
                    {key for key, _label in CHANNEL_CATALOG},
                )
                self.store.set_channel_tests(self._channel_test_results)
            except Exception as exc:  # noqa: BLE001 - 持久化失败不影响本次测试结果
                self.logger.warning("保存渠道测试结果失败: %s", exc)
            return {
                "ok": True,
                "action": action,
                "channel": channel,
                "delivered": ok,
                "result": {
                    "delivered": list(dispatch_result.delivered),
                    "failed": list(dispatch_result.failed),
                    "skipped": list(dispatch_result.skipped),
                },
            }
        if action == "refresh_balance":
            await self._refresh_balance(force=True)
            return {"ok": True, "action": action, "balance": self._balance_payload()}
        if action == "refresh_usage":
            await self._refresh_usage(force=True)
            return {"ok": True, "action": action, "usage": self._usage_payload()}
        if action == "run_cycle":
            await self._run_probe_cycle()
            return {
                "ok": True,
                "action": action,
                "dashboard": self._dashboard_payload(locale),
            }
        if action == "detect_http":
            token = str(
                payload.get("token") or self._cfg("http_token", "") or ""
            ).strip()
            try:
                candidates = await detect_onebot_http_api(token=token)
            except Exception as exc:  # noqa: BLE001 - 检测失败返回错误给前端
                return {
                    "ok": False,
                    "action": action,
                    "error": f"detect failed: {exc}" if en else f"检测失败：{exc}",
                }
            return {
                "ok": True,
                "action": action,
                "candidates": candidates,
                "available": [item for item in candidates if item.get("ok")],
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
        self._emit_system_metrics(emit)
        return "\n".join(out) + "\n"

    def _emit_system_metrics(self, emit: Any) -> None:
        """追加服务器 / 进程 / 网络指标（仅采集可用时输出）。"""
        sys_info = self._system_snapshot()
        if not sys_info.get("available"):
            return

        def _section(name: str) -> dict[str, Any]:
            raw = sys_info.get(name)
            return raw if isinstance(raw, dict) else {}

        cpu = _section("cpu")
        memory = _section("memory")
        disk = _section("disk")
        process = _section("process")
        host = _section("system")
        net = _section("net")
        emit(
            "astrbot_watchdog_system_cpu_percent",
            "Host CPU usage percent",
            [("", cpu.get("percent", 0.0))],
        )
        emit(
            "astrbot_watchdog_system_memory_used_bytes",
            "Host used memory in bytes",
            [("", memory.get("used_bytes", 0))],
        )
        emit(
            "astrbot_watchdog_system_memory_total_bytes",
            "Host total memory in bytes",
            [("", memory.get("total_bytes", 0))],
        )
        emit(
            "astrbot_watchdog_system_memory_percent",
            "Host memory usage percent",
            [("", memory.get("percent", 0.0))],
        )
        if disk:
            emit(
                "astrbot_watchdog_system_disk_used_bytes",
                "Used bytes on the AstrBot data partition",
                [("", disk.get("used_bytes", 0))],
            )
            emit(
                "astrbot_watchdog_system_disk_total_bytes",
                "Total bytes on the AstrBot data partition",
                [("", disk.get("total_bytes", 0))],
            )
            emit(
                "astrbot_watchdog_system_disk_percent",
                "Disk usage percent on the AstrBot data partition",
                [("", disk.get("percent", 0.0))],
            )
        emit(
            "astrbot_watchdog_process_rss_bytes",
            "AstrBot process resident memory in bytes",
            [("", process.get("rss_bytes", 0))],
        )
        emit(
            "astrbot_watchdog_process_cpu_percent",
            "AstrBot process CPU percent (normalized by core count)",
            [("", process.get("cpu_percent", 0.0))],
        )
        emit(
            "astrbot_watchdog_system_uptime_seconds",
            "Host uptime in seconds",
            [("", host.get("uptime_seconds", 0))],
        )
        sent_rate = net.get("sent_rate_bps")
        recv_rate = net.get("recv_rate_bps")
        if sent_rate is not None and recv_rate is not None:
            emit(
                "astrbot_watchdog_net_sent_rate_bytes_per_second",
                "Host network send rate in bytes per second",
                [("", sent_rate)],
            )
            emit(
                "astrbot_watchdog_net_recv_rate_bytes_per_second",
                "Host network receive rate in bytes per second",
                [("", recv_rate)],
            )

    def _system_snapshot(self) -> dict[str, Any]:
        """采集服务器/进程状态；psutil 缺失或采集失败时降级返回 available=False。"""
        sampler = getattr(self, "_sys_sampler", None)
        if sampler is None:
            return {"available": False, "reason": "未初始化"}
        try:
            return sampler.collect()
        except Exception as exc:  # noqa: BLE001 - 系统状态采集失败不影响看板主功能
            self.logger.warning("采集服务器状态失败: %s", exc)
            return {"available": False, "reason": str(exc)}

    def _trend_payload(self, now: float | None = None) -> dict[str, Any]:
        """构造看板趋势图数据：服务器指标历史点 + 近 7 天可用率。"""
        now = time.time() if now is None else float(now)
        sampler = getattr(self, "_sys_sampler", None)
        system_points = sampler.history() if sampler is not None else []
        availability: list[dict[str, Any]] = []
        targets = list(self._targets)
        target_n = max(1, len(targets))
        today_start = (
            datetime.fromtimestamp(now)
            .replace(hour=0, minute=0, second=0, microsecond=0)
            .timestamp()
        )
        for offset in range(6, -1, -1):
            key = _day_key(now - 86400 * offset)
            offline_seconds = 0.0
            offline_count = 0
            for tgt in targets:
                bucket = self._stats_bucket(tgt)
                days = (
                    bucket.get("days") if isinstance(bucket.get("days"), dict) else {}
                )
                row = days.get(key) if isinstance(days, dict) else None
                if isinstance(row, dict):
                    offline_seconds += float(row.get("offline_seconds", 0.0) or 0.0)
                    offline_count += int(row.get("offline_count", 0) or 0)
            span = 86400.0
            if offset == 0:
                # 今天按已过时长折算，避免凌晨显示可用率被整天稀释。
                span = max(60.0, min(86400.0, now - today_start))
            total = span * target_n
            if total > 0:
                uptime = max(0.0, min(100.0, 100.0 * (1.0 - offline_seconds / total)))
            else:
                uptime = 100.0
            availability.append(
                {
                    "date": key,
                    "label": key[5:],
                    "uptime": round(uptime, 2),
                    "offline_count": offline_count,
                    "offline_seconds": round(offline_seconds, 1),
                }
            )
        try:
            maintenance_active, maintenance_until = self._maintenance_now()
            maintenance = {
                "active": bool(maintenance_active),
                "until": maintenance_until.timestamp() if maintenance_until else 0.0,
            }
        except Exception:  # noqa: BLE001 - 维护窗口解析失败不影响看板
            maintenance = {"active": False, "until": 0.0}
        return {
            "system": system_points,
            "availability": availability,
            "maintenance": maintenance,
        }

    def _channel_details(
        self, built: list[Any] | None = None, locale: str = "zh-CN"
    ) -> tuple[list[dict[str, Any]], list[str]]:
        """看板「通知渠道」面板数据：启用/配置状态、问题提示、熔断与最近测试。"""
        en = is_english_locale(locale)
        sep = ": " if en else "："
        try:
            ch_cfg = self._channels_cfg()
        except Exception:  # noqa: BLE001
            ch_cfg = {}
        if not isinstance(ch_cfg, dict):
            ch_cfg = {}
        if built is None:
            try:
                built = self._build_notifiers()
            except Exception:  # noqa: BLE001
                built = []
        names = [str(getattr(item, "name", "")) for item in built]
        try:
            warnings = self._channels_config_warnings(locale)
        except Exception:  # noqa: BLE001
            warnings = []
        try:
            breaker_snap = self._breaker.snapshot()
        except Exception:  # noqa: BLE001
            breaker_snap = {}
        now = time.time()

        def _enabled(key: str) -> bool:
            if key == "platform":
                return any(
                    bool((ch_cfg.get(pk) or {}).get("enable"))
                    for pk in ("qq_official", "webchat")
                )
            sub = ch_cfg.get(key)
            return bool(sub.get("enable")) if isinstance(sub, dict) else False

        details: list[dict[str, Any]] = []
        for key, _label in CHANNEL_CATALOG:
            label = channel_label(key, locale)
            enabled = _enabled(key)
            if key == "platform":
                configured = any(name.startswith("platform:") for name in names)
                entries = [
                    st
                    for name, st in breaker_snap.items()
                    if name.startswith("platform:")
                ]
            else:
                configured = key in names
                st = breaker_snap.get(key)
                entries = [st] if isinstance(st, dict) else []
            issues = [item for item in warnings if item.startswith(label + sep)]
            if enabled and not configured and not issues:
                issues.append(
                    f"{label}{sep}"
                    + (
                        "configuration incomplete or no session bound"
                        if en
                        else "配置不完整或未绑定会话"
                    )
                )
            failures = max((int(st.get("failures", 0)) for st in entries), default=0)
            open_until = max(
                (float(st.get("open_until", 0.0)) for st in entries), default=0.0
            )
            is_open = open_until > now
            last = self._channel_test_results.get(key)
            details.append(
                {
                    "key": key,
                    "label": label,
                    "enabled": enabled,
                    "configured": configured,
                    "issues": issues,
                    "breaker": {
                        "failures": failures,
                        "open": is_open,
                        "remaining": int(max(0.0, open_until - now)) if is_open else 0,
                    },
                    "last_test": dict(last) if isinstance(last, dict) else None,
                }
            )
        return details, warnings

    def _dashboard_payload(self, locale: str = "zh-CN") -> dict[str, Any]:
        """汇总视图看板数据：各目标状态 / 统计 / 未送达 / 熔断 / 最近事件。"""
        # 看板轮询顺带触发到期后的后台刷新（不阻塞本次响应）。
        for hook_name in ("_schedule_balance_refresh", "_schedule_usage_refresh"):
            hook = getattr(self, hook_name, None)
            if callable(hook):
                try:
                    hook()
                except Exception:  # noqa: BLE001
                    pass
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
                    "offline_cause": str(sm_obj.snapshot.offline_cause or ""),
                    "offline_cause_ts": float(sm_obj.snapshot.offline_cause_ts or 0.0),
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
            built_notifiers = self._build_notifiers()
        except Exception:  # noqa: BLE001
            built_notifiers = []
        channels = [str(getattr(item, "name", "")) for item in built_notifiers]
        channel_details, channel_warnings = self._channel_details(
            built_notifiers, locale
        )
        return {
            "enabled": bool(self._cfg("enabled", True)),
            "targets": targets,
            "undelivered": len(self.store.pending_undelivered()),
            "breaker": self._breaker.snapshot(),
            "channels": channels,
            "channel_details": channel_details,
            "channel_warnings": channel_warnings,
            "events": events,
            "system": self._system_snapshot(),
            "trend": self._trend_payload(now),
            "balance": self._balance_payload(),
            "usage": self._usage_payload(),
            "now": now,
        }
