"""QQ 看门狗插件 — UsageMixin：Token 用量明细（看板 / 命令）与定时推送。"""

from __future__ import annotations

import asyncio
import time
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from typing import Any

from .i18n import t
from .usage import aggregate_ranges
from .usage import clean_label
from .usage import fmt_rate
from .usage import fmt_tokens
from .usage import local_day_bounds
from .usage import normalize_period
from .usage import normalize_row
from .utils import _fmt_ts
from .utils import _parse_hhmm
from .utils import _parse_weekdays

_USAGE_TTL = 60.0
_USAGE_TOP = 5


async def fetch_usage_rows(db: Any, start_utc: datetime) -> list[dict[str, Any]]:
    """查询 AstrBot ``chat_usage`` 视图（新请求账本 ∪ 历史统计），返回规范化记录。

    数据库不可用或 AstrBot 版本过旧时由调用方捕获异常并降级提示。
    """
    from sqlalchemy import select

    from astrbot.core.db.chat_usage import chat_usage

    start_naive = start_utc.astimezone(UTC).replace(tzinfo=None)
    async with db.get_db() as session:
        result = await session.execute(
            select(chat_usage).where(chat_usage.c.created_at >= start_naive)
        )
        rows = result.mappings().all()
    out: list[dict[str, Any]] = []
    for row in rows:
        rec = normalize_row(row)
        if rec is not None:
            out.append(rec)
    return out


class UsageMixin:
    """UsageMixin：只承载方法，不定义 __init__；由 main.QQWatchdogPlugin 多继承。"""

    # ------------------------------------------------------------------
    # 配置与缓存
    # ------------------------------------------------------------------
    def _usage_enabled(self) -> bool:
        return bool(self._cfg("usage_enable", True))

    def _usage_state(self) -> dict[str, Any]:
        cache = getattr(self, "_usage_cache", None)
        if not isinstance(cache, dict):
            cache = {
                "at": 0.0,
                "today": {},
                "yesterday": {},
                "week": {},
                "error": "",
            }
            self._usage_cache = cache
        return cache

    def _usage_due(self) -> bool:
        at = float(self._usage_state().get("at") or 0.0)
        return at <= 0.0 or (time.time() - at) >= _USAGE_TTL

    def _usage_payload(self) -> dict[str, Any]:
        """看板用的用量快照（只读缓存，不发起查询）。"""
        state = self._usage_state()
        at = float(state.get("at") or 0.0)
        enabled = self._usage_enabled()
        return {
            "enabled": enabled,
            "updated_at": at,
            "stale": bool(enabled and (at <= 0.0 or (time.time() - at) >= _USAGE_TTL)),
            "error": str(state.get("error") or ""),
            "today": state.get("today") or {},
            "yesterday": state.get("yesterday") or {},
            "week": state.get("week") or {},
        }

    # ------------------------------------------------------------------
    # 刷新
    # ------------------------------------------------------------------
    def _schedule_usage_refresh(self) -> None:
        """看板轮询时触发到期后的后台刷新（不阻塞本次响应）。"""
        if not self._usage_enabled():
            return
        if not self._usage_due():
            return
        task = getattr(self, "_usage_task", None)
        if task is not None and not task.done():
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        try:
            self._usage_task = loop.create_task(self._refresh_usage())
        except Exception:  # noqa: BLE001
            self._usage_task = None

    def _on_usage_config_changed(self) -> None:
        """用量配置变化后清空缓存时间，下次立即按新配置查询。"""
        self._usage_state()["at"] = 0.0
        try:
            self._schedule_usage_refresh()
        except Exception:  # noqa: BLE001
            pass

    async def _refresh_usage(self, *, force: bool = False) -> dict[str, Any]:
        """读取 chat_usage 并聚合今日 / 昨日 / 近 7 天；返回最新快照。"""
        lock = getattr(self, "_usage_lock", None)
        if lock is None:
            lock = asyncio.Lock()
            self._usage_lock = lock
        async with lock:
            state = self._usage_state()
            at = float(state.get("at") or 0.0)
            if not force and at > 0.0 and (time.time() - at) < _USAGE_TTL:
                return self._usage_payload()
            if not self._usage_enabled():
                self._usage_cache = {
                    "at": time.time(),
                    "today": {},
                    "yesterday": {},
                    "week": {},
                    "error": "",
                }
                return self._usage_payload()
            bounds = local_day_bounds()
            rows: list[dict[str, Any]] = []
            error = ""
            getter = getattr(self.context, "get_db", None)
            if not callable(getter):
                error = "当前 AstrBot 未提供数据库接口（需要 v4.30+）"
            else:
                try:
                    db = getter()
                    rows = await fetch_usage_rows(
                        db, bounds["week_start"].astimezone(UTC)
                    )
                except Exception as exc:  # noqa: BLE001 - 数据库异常不抛出到看板/命令
                    error = f"{type(exc).__name__}: {exc}"
                    self.logger.warning("读取 Token 用量失败: %s", error)
            summaries = aggregate_ranges(
                rows,
                now=bounds["now"],
                top_sessions=_USAGE_TOP,
                top_plugins=_USAGE_TOP,
            )
            self._usage_cache = {
                "at": time.time(),
                "today": summaries["today"],
                "yesterday": summaries["yesterday"],
                "week": summaries["week"],
                "error": error,
            }
            return self._usage_payload()

    # ------------------------------------------------------------------
    # 文案格式化
    # ------------------------------------------------------------------
    def _usage_entry_lines(
        self,
        items: Any,
        locale: str,
        *,
        unknown_key: str,
        name_limit: int = 48,
    ) -> list[str]:
        lines: list[str] = []
        if not isinstance(items, list):
            return lines
        for item in items:
            if not isinstance(item, dict):
                continue
            raw_name = str(item.get("name") or "").strip()
            name = (
                clean_label(raw_name, name_limit)
                if raw_name
                else t(unknown_key, locale)
            )
            lines.append(
                t(
                    "cmd_usage_item",
                    locale,
                    name=name,
                    tokens=fmt_tokens(item.get("total")),
                    calls=fmt_tokens(item.get("calls")),
                )
            )
        return lines

    def _usage_section_lines(self, summary: Any, locale: str) -> list[str]:
        data = summary if isinstance(summary, dict) else {}
        lines: list[str] = []
        sections = (
            ("cmd_usage_by_model", "models", "usage_unknown_model"),
            ("cmd_usage_by_session", "sessions", "usage_unknown_session"),
            ("cmd_usage_by_plugin", "plugins", "usage_main_flow"),
        )
        for title_key, list_key, unknown_key in sections:
            entries = self._usage_entry_lines(
                data.get(list_key), locale, unknown_key=unknown_key
            )
            if entries:
                lines.append(t(title_key, locale, limit=len(entries)))
                lines.extend(entries)
        return lines

    def _usage_summary_lines(self, summary: Any, locale: str) -> list[str]:
        data = summary if isinstance(summary, dict) else {}
        if not int(data.get("calls") or 0):
            return [t("cmd_usage_empty", locale)]
        lines = [
            t(
                "cmd_usage_total",
                locale,
                total=fmt_tokens(data.get("total")),
                calls=fmt_tokens(data.get("calls")),
                success=fmt_tokens(data.get("success")),
            ),
            t(
                "cmd_usage_breakdown",
                locale,
                input=fmt_tokens(data.get("input")),
                other=fmt_tokens(data.get("input_other")),
                cached=fmt_tokens(data.get("input_cached")),
                rate=fmt_rate(data.get("cache_hit_rate")),
                output=fmt_tokens(data.get("output")),
            ),
        ]
        lines.extend(self._usage_section_lines(data, locale))
        return lines

    def _format_usage_text(
        self,
        payload: dict[str, Any],
        locale: str,
        period: str = "",
    ) -> str:
        """格式化 ``/wd_usage`` 命令回复。"""
        if not payload.get("enabled"):
            return t("cmd_usage_disabled", locale)
        key = normalize_period(period)
        if key is None:
            return t("cmd_usage_bad_range", locale, value=str(period))
        header = t("cmd_usage_header", locale, label=t(f"usage_range_{key}", locale))
        payload_key = {"today": "today", "yesterday": "yesterday", "7d": "week"}[key]
        lines = [header]
        lines.extend(self._usage_summary_lines(payload.get(payload_key) or {}, locale))
        error = str(payload.get("error") or "")
        if error:
            lines.append(t("cmd_usage_error", locale, error=error))
        updated = float(payload.get("updated_at") or 0.0)
        if updated:
            lines.append(t("cmd_usage_updated", locale, time=_fmt_ts(updated)))
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # 定时推送（每日 / 每周）
    # ------------------------------------------------------------------
    async def _render_usage_push(
        self, kind: str, now: datetime | None = None
    ) -> tuple[str, str]:
        """渲染用量推送正文：昨日 + 近 7 天汇总与近 7 天明细。"""
        now = now or datetime.now()
        umo = str(self._cfg("platform_umo", "") or "") or None
        locale = await self._get_locale_for(umo)
        title_key = (
            "usage_push_daily_title" if kind == "daily" else "usage_push_weekly_title"
        )
        title = t(title_key, locale, date=now.strftime("%Y-%m-%d"))
        payload = await self._refresh_usage(force=True)
        if not payload.get("enabled"):
            return title, t("cmd_usage_disabled", locale)
        error = str(payload.get("error") or "")
        if error:
            return title, t("cmd_usage_error", locale, error=error)
        yesterday = payload.get("yesterday")
        week = payload.get("week")
        y_data: dict[str, Any] = yesterday if isinstance(yesterday, dict) else {}
        w_data: dict[str, Any] = week if isinstance(week, dict) else {}
        lines: list[str] = []
        if not int(w_data.get("calls") or 0) and not int(y_data.get("calls") or 0):
            lines.append(t("cmd_usage_empty", locale))
        else:
            y_date = (now - timedelta(days=1)).strftime("%m-%d")
            lines.append(
                t(
                    "usage_push_yesterday",
                    locale,
                    date=y_date,
                    total=fmt_tokens(y_data.get("total")),
                    calls=fmt_tokens(y_data.get("calls")),
                    success=fmt_tokens(y_data.get("success")),
                )
            )
            if int(y_data.get("calls") or 0):
                lines.append(self._usage_breakdown_line(y_data, locale))
            lines.append(
                t(
                    "usage_push_week",
                    locale,
                    start=(now - timedelta(days=7)).strftime("%m-%d"),
                    end=y_date,
                    total=fmt_tokens(w_data.get("total")),
                    calls=fmt_tokens(w_data.get("calls")),
                    success=fmt_tokens(w_data.get("success")),
                )
            )
            if int(w_data.get("calls") or 0):
                lines.append(self._usage_breakdown_line(w_data, locale))
                lines.append(
                    t(
                        "usage_push_avg",
                        locale,
                        avg=fmt_tokens(int(round(int(w_data.get("total") or 0) / 7.0))),
                    )
                )
                lines.extend(self._usage_section_lines(w_data, locale))
        lines.append(t("cmd_usage_updated", locale, time=_fmt_ts(time.time())))
        return title, "\n".join(lines)

    @staticmethod
    def _usage_breakdown_line(data: dict[str, Any], locale: str) -> str:
        return t(
            "cmd_usage_breakdown",
            locale,
            input=fmt_tokens(data.get("input")),
            other=fmt_tokens(data.get("input_other")),
            cached=fmt_tokens(data.get("input_cached")),
            rate=fmt_rate(data.get("cache_hit_rate")),
            output=fmt_tokens(data.get("output")),
        )

    async def _maybe_usage_push(self, now: datetime | None = None) -> bool:
        """到点后发送用量日报 / 周报（各自独立去重）；发送任一返回 True。"""
        if not self._usage_enabled():
            return False
        now = now or datetime.now()
        today = now.strftime("%Y-%m-%d")
        meta = self.store.get_meta()
        changed = False
        sent = False

        if bool(self._cfg("usage_daily_enable", False)):
            parsed = _parse_hhmm(self._cfg("usage_daily_time", "09:00"))
            if (
                parsed is not None
                and (now.hour, now.minute) >= parsed
                and meta.get("usage_daily_date") != today
            ):
                title, body = await self._render_usage_push("daily", now)
                await self._send_rendered("usage_daily", title, body, "usage_daily")
                meta["usage_daily_date"] = today
                changed = True
                sent = True
                self.logger.info("已发送 Token 用量日报（%s）", today)

        if bool(self._cfg("usage_weekly_enable", False)):
            weekdays = _parse_weekdays(self._cfg("usage_weekly_weekday", "mon"))
            if not weekdays:
                weekdays = {0}
            parsed = _parse_hhmm(self._cfg("usage_weekly_time", "09:00"))
            if (
                parsed is not None
                and now.weekday() in weekdays
                and (now.hour, now.minute) >= parsed
                and meta.get("usage_weekly_date") != today
            ):
                title, body = await self._render_usage_push("weekly", now)
                await self._send_rendered("usage_weekly", title, body, "usage_weekly")
                meta["usage_weekly_date"] = today
                changed = True
                sent = True
                self.logger.info("已发送 Token 用量周报（%s）", today)

        if changed:
            self.store.set_meta(meta)
        return sent
