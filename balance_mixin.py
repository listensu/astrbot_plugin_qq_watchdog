"""QQ 看门狗插件 — BalanceMixin：读取 AstrBot 已配置模型提供商并查询账户余额。"""

from __future__ import annotations

import asyncio
import time
from typing import Any

from .balance import build_balance_queries
from .balance import failed_result
from .balance import format_money
from .balance import query_balance
from .balance import unsupported_result
from .i18n import t
from .utils import _fmt_ts
from .utils import _safe_int


class BalanceMixin:
    """BalanceMixin：只承载方法，不定义 __init__；由 main.QQWatchdogPlugin 多继承。"""

    # 以下成员由 QQWatchdogPlugin.__init__ 或其他 Mixin 提供：仅作类型声明，运行期不赋值。
    _balance_task: Any
    _cfg: Any
    _maintenance_active: Any
    _quiet_now: Any
    _send_rendered: Any
    context: Any
    logger: Any

    _BALANCE_TIMEOUT = 8.0

    # ------------------------------------------------------------------
    # 配置与缓存
    # ------------------------------------------------------------------
    def _balance_enabled(self) -> bool:
        return bool(self._cfg("balance_enable", True))

    def _balance_interval(self) -> int:
        return max(30, _safe_int(self._cfg("balance_refresh_interval", 300), 300))

    def _balance_threshold(self) -> float:
        try:
            return max(0.0, float(self._cfg("balance_alert_threshold", 0) or 0))
        except (TypeError, ValueError):
            return 0.0

    def _balance_state(self) -> dict[str, Any]:
        cache = getattr(self, "_balance_cache", None)
        if not isinstance(cache, dict):
            cache = {"at": 0.0, "providers": [], "errors": []}
            self._balance_cache = cache
        return cache

    def _balance_due(self) -> bool:
        state = self._balance_state()
        at = float(state.get("at") or 0.0)
        return at <= 0.0 or (time.time() - at) >= self._balance_interval()

    def _balance_provider_dicts(self) -> list[dict[str, Any]]:
        """读取 AstrBot 当前加载的对话模型 Provider 配置（不记录密钥）。"""
        getter = getattr(self.context, "get_all_providers", None)
        raw: list[Any] = []
        if callable(getter):
            try:
                raw = list(getter() or [])
            except Exception as exc:  # noqa: BLE001
                self.logger.warning("读取模型提供商列表失败: %s", exc)
                raw = []
        items: list[dict[str, Any]] = []
        for prov in raw:
            cfg = getattr(prov, "provider_config", None)
            if not isinstance(cfg, dict):
                continue
            if cfg.get("enable") is False:
                continue
            keys: list[str] = []
            get_keys = getattr(prov, "get_keys", None)
            try:
                if callable(get_keys):
                    keys = [
                        str(k).strip() for k in (get_keys() or []) if str(k).strip()
                    ]
            except Exception:  # noqa: BLE001
                keys = []
            if not keys:
                raw_key = cfg.get("key")
                if isinstance(raw_key, (list, tuple)):
                    keys = [str(k).strip() for k in raw_key if str(k).strip()]
                elif raw_key:
                    keys = [str(raw_key).strip()]
            pid = str(cfg.get("id") or "").strip()
            if not pid:
                meta = getattr(prov, "meta", None)
                try:
                    pid = str(meta().id) if callable(meta) else ""
                except Exception:  # noqa: BLE001
                    pid = ""
            model = str(cfg.get("model") or getattr(prov, "model_name", "") or "")
            items.append(
                {
                    "id": pid or model or "provider",
                    "name": pid or model or "provider",
                    "preset": str(cfg.get("provider") or ""),
                    "type": str(cfg.get("type") or ""),
                    "api_base": str(cfg.get("api_base") or ""),
                    "model": model,
                    "keys": keys,
                }
            )
        return items

    def _balance_payload(self) -> dict[str, Any]:
        """看板/命令用的余额快照（只读缓存，不发起网络请求）。"""
        state = self._balance_state()
        at = float(state.get("at") or 0.0)
        interval = self._balance_interval()
        enabled = self._balance_enabled()
        return {
            "enabled": enabled,
            "updated_at": at,
            "interval": interval,
            "stale": bool(enabled and (at <= 0.0 or (time.time() - at) >= interval)),
            "threshold": self._balance_threshold(),
            "providers": state.get("providers") or [],
            "errors": state.get("errors") or [],
        }

    # ------------------------------------------------------------------
    # 刷新（后台任务 / 看板按钮 / 命令共用）
    # ------------------------------------------------------------------
    def _schedule_balance_refresh(self) -> None:
        """条件满足时在后台刷新余额（已到期且当前无进行中的任务）。"""
        if not self._balance_enabled():
            return
        if not self._balance_due():
            return
        task = getattr(self, "_balance_task", None)
        if task is not None and not task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        try:
            self._balance_task = loop.create_task(self._refresh_balance())
        except Exception:  # noqa: BLE001
            self._balance_task = None

    def _on_balance_config_changed(self) -> None:
        """余额相关配置变更后清空缓存时间，下一轮立即按新配置刷新。"""
        state = self._balance_state()
        state["at"] = 0.0
        try:
            self._schedule_balance_refresh()
        except Exception:  # noqa: BLE001
            pass

    async def _refresh_balance(self, *, force: bool = False) -> dict[str, Any]:
        """查询全部已配置 Provider 的余额并写入缓存；返回最新快照。"""
        lock = getattr(self, "_balance_lock", None)
        if lock is None:
            lock = asyncio.Lock()
            self._balance_lock = lock
        async with lock:
            if not force and not self._balance_due():
                return self._balance_payload()
            if not self._balance_enabled():
                self._balance_cache = {
                    "at": time.time(),
                    "providers": [],
                    "errors": [],
                }
                return self._balance_payload()
            providers = self._balance_provider_dicts()
            raw_custom = self._cfg("balance_custom", [])
            if isinstance(raw_custom, str):
                custom = [raw_custom]
            elif isinstance(raw_custom, (list, tuple)):
                custom = [str(x) for x in raw_custom]
            else:
                custom = []
            queries, unsupported, errors = build_balance_queries(providers, custom)
            results: list[dict[str, Any]] = []
            if queries:
                gathered = await asyncio.gather(
                    *(query_balance(q, timeout=self._BALANCE_TIMEOUT) for q in queries),
                    return_exceptions=True,
                )
                for query, item in zip(queries, gathered):
                    if isinstance(item, BaseException):
                        item = failed_result(query, str(item) or type(item).__name__)
                    results.append(item)
            results.extend(unsupported_result(prov) for prov in unsupported)
            self._balance_cache = {
                "at": time.time(),
                "providers": results,
                "errors": errors,
            }
            self._log_balance_results(results, errors)
            try:
                await self._maybe_alert_low_balance(results)
            except Exception as exc:  # noqa: BLE001 - 告警失败不影响余额展示
                self.logger.warning("模型余额不足告警发送失败: %s", exc)
            return self._balance_payload()

    def _log_balance_results(
        self, results: list[dict[str, Any]], errors: list[str]
    ) -> None:
        """记录一行汇总日志（只含金额与错误，绝不含密钥）。

        刷新汇总用 debug 级别：余额按周期反复刷新，用 info 会在默认 INFO
        日志级别下周期性刷屏；排查时把日志级别调到 debug 才看得到。
        自定义余额源配置错误仍用 warning，保证配置问题不被淹没。
        """
        parts: list[str] = []
        for item in results:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or item.get("id") or "")
            if item.get("supported") is False:
                parts.append(f"{name}: 未适配")
            elif item.get("ok"):
                amounts = "、".join(
                    format_money(
                        entry.get("total"), str(entry.get("currency") or "CNY")
                    )
                    for entry in (item.get("balances") or [])
                    if isinstance(entry, dict)
                )
                parts.append(f"{name}: {amounts or '—'}")
            else:
                parts.append(f"{name}: 失败（{item.get('error') or '未知错误'}）")
        if parts:
            # 成功汇总降为 debug，避免周期刷新在 INFO 级别下刷屏（2026-12-23 由 info 调整）。
            self.logger.debug("模型余额刷新完成：%s", " | ".join(parts))
        for err in errors:
            self.logger.warning("自定义余额源配置有误: %s", err)

    # ------------------------------------------------------------------
    # 低余额告警
    # ------------------------------------------------------------------
    @staticmethod
    def _lowest_balance(
        item: dict[str, Any], threshold: float
    ) -> tuple[str, float] | None:
        """返回低于阈值的最低余额 (币种, 金额)；没有则返回 None。"""
        lowest: tuple[str, float] | None = None
        accounts = item.get("accounts")
        sources: list[Any] = (
            list(accounts)
            if isinstance(accounts, list) and accounts
            else [{"ok": bool(item.get("ok")), "balances": item.get("balances") or []}]
        )
        for account in sources:
            if not isinstance(account, dict) or account.get("ok") is False:
                continue
            for entry in account.get("balances") or []:
                if not isinstance(entry, dict):
                    continue
                raw_total = entry.get("total")
                if raw_total is None:
                    continue
                try:
                    total = float(raw_total)
                except (TypeError, ValueError):
                    continue
                if total <= threshold and (lowest is None or total < lowest[1]):
                    lowest = (str(entry.get("currency") or "CNY"), total)
        return lowest

    async def _maybe_alert_low_balance(self, results: list[dict[str, Any]]) -> None:
        """任一账户余额 ≤ 阈值时经现有渠道告警；同一 Provider 受告警冷却约束。"""
        threshold = self._balance_threshold()
        alerted = getattr(self, "_balance_alerted", None)
        if not isinstance(alerted, dict):
            alerted = {}
            self._balance_alerted = alerted
        if threshold <= 0:
            return
        if self._maintenance_active() or self._quiet_now():
            return
        now = time.time()
        cooldown = max(60, _safe_int(self._cfg("alert_cooldown", 600), 600))
        for item in results:
            if not isinstance(item, dict):
                continue
            pid = str(item.get("id") or "")
            if not pid:
                continue
            low = self._lowest_balance(item, threshold)
            if low is None:
                alerted.pop(pid, None)
                continue
            last = float(alerted.get(pid) or 0.0)
            if last and now - last < cooldown:
                continue
            name = str(item.get("name") or pid)
            currency, total = low
            title = t("balance_alert_title", "zh-CN", name=name)
            body = t(
                "balance_alert_body",
                "zh-CN",
                name=name,
                amount=format_money(total, currency),
                threshold=format_money(threshold, currency),
                time=_fmt_ts(now),
            )
            await self._send_rendered("balance", title, body, name)
            alerted[pid] = now

    # ------------------------------------------------------------------
    # 命令文案
    # ------------------------------------------------------------------
    def _format_entries(
        self, entries: list[Any], locale: str, threshold: float = 0.0
    ) -> str:
        parts: list[str] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            currency = str(entry.get("currency") or "CNY")
            raw_total = entry.get("total")
            if raw_total is None:
                continue
            try:
                total = float(raw_total)
            except (TypeError, ValueError):
                continue
            text = format_money(total, currency)
            if entry.get("spent") is not None and entry.get("limit") is not None:
                text += t(
                    "balance_detail_spent",
                    locale,
                    spent=format_money(entry.get("spent"), currency),
                    limit=format_money(entry.get("limit"), currency),
                )
            details: list[str] = []
            if entry.get("cash") is not None:
                details.append(
                    t(
                        "balance_detail_cash",
                        locale,
                        value=format_money(entry.get("cash"), currency),
                    )
                )
            if entry.get("gifted") is not None:
                details.append(
                    t(
                        "balance_detail_gift",
                        locale,
                        value=format_money(entry.get("gifted"), currency),
                    )
                )
            if entry.get("frozen") is not None and float(entry.get("frozen") or 0) > 0:
                details.append(
                    t(
                        "balance_detail_frozen",
                        locale,
                        value=format_money(entry.get("frozen"), currency),
                    )
                )
            if entry.get("credit") is not None:
                details.append(
                    t(
                        "balance_detail_credit",
                        locale,
                        value=format_money(entry.get("credit"), currency),
                    )
                )
            if details:
                text += "（" + " · ".join(details) + "）"
            if threshold > 0 and total <= threshold:
                text += t("balance_low_mark", locale)
            parts.append(text)
        return "；".join(parts) if parts else t("cmd_balance_no_amount", locale)

    def _format_balance_text(self, payload: dict[str, Any], locale: str) -> str:
        """格式化 /wd_balance 命令回复。"""
        if not payload.get("enabled"):
            return t("cmd_balance_disabled", locale)
        providers = payload.get("providers") or []
        lines: list[str] = []
        if not providers and not payload.get("errors"):
            return t("cmd_balance_empty", locale)
        if providers:
            lines.append(t("cmd_balance_header", locale))
        threshold = float(payload.get("threshold") or 0.0)
        for item in providers:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or item.get("id") or "")
            if item.get("supported") is False:
                lines.append(t("cmd_balance_unsupported", locale, name=name))
                continue
            accounts = [
                acc for acc in (item.get("accounts") or []) if isinstance(acc, dict)
            ]
            if not accounts:
                accounts = [
                    {
                        "hint": "",
                        "ok": bool(item.get("ok")),
                        "error": item.get("error", ""),
                        "balances": item.get("balances") or [],
                    }
                ]
            multi = len(accounts) > 1
            for acc in accounts:
                label = name
                if multi and acc.get("hint"):
                    label = t(
                        "cmd_balance_key_name", locale, name=name, hint=acc["hint"]
                    )
                if acc.get("ok"):
                    lines.append(
                        t(
                            "cmd_balance_line",
                            locale,
                            name=label,
                            amount=self._format_entries(
                                acc.get("balances") or [], locale, threshold
                            ),
                        )
                    )
                else:
                    lines.append(
                        t(
                            "cmd_balance_error",
                            locale,
                            name=label,
                            error=str(acc.get("error") or "未知错误"),
                        )
                    )
        for err in payload.get("errors") or []:
            lines.append(t("cmd_balance_config_error", locale, error=str(err)))
        updated = float(payload.get("updated_at") or 0.0)
        if updated:
            lines.append(t("cmd_balance_updated", locale, time=_fmt_ts(updated)))
        if threshold > 0:
            lines.append(
                t(
                    "cmd_balance_threshold",
                    locale,
                    threshold=format_money(threshold, "CNY"),
                )
            )
        return "\n".join(lines)
