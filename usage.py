"""Token 用量统计（读取 AstrBot 的 chat_usage 账本并按本地自然日聚合）。

AstrBot 会把每次模型请求写入 ``chat_request_stats``（历史数据在 ``provider_stats``），
框架内部用 ``chat_usage`` 视图合并两张表。本模块只做纯逻辑聚合与格式化，不依赖
AstrBot，便于单测；真正的数据库查询由 ``usage_mixin`` 负责。

口径与 AstrBot 统计页一致：

* ``token_input_other``：未命中缓存的输入 token；
* ``token_input_cached``：命中缓存的输入 token；
* ``token_output``：输出 token；
* ``总 tokens = (未缓存输入 + 缓存输入) + 输出``。
"""

from __future__ import annotations

import re
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from typing import Any
from typing import Iterable
from typing import Mapping

SUCCESS_STATUSES = frozenset({"completed", "success", "ok"})

_PERIOD_ALIASES: dict[str, str] = {
    "": "7d",
    "7d": "7d",
    "week": "7d",
    "7": "7d",
    "近7天": "7d",
    "近7日": "7d",
    "today": "today",
    "今日": "today",
    "今天": "today",
    "yesterday": "yesterday",
    "昨日": "yesterday",
    "昨天": "yesterday",
}


def normalize_period(period: Any) -> str | None:
    """把命令参数归一为 ``today`` / ``yesterday`` / ``7d``；不认识返回 None。"""
    key = str(period or "").strip().lower()
    return _PERIOD_ALIASES.get(key)


def ensure_utc(value: Any) -> datetime | None:
    """把 datetime / 字符串时间转为带 UTC 时区的 datetime；无法解析返回 None。"""
    dt: datetime | None = None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str) and value.strip():
        text = value.strip().replace("T", " ")
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            return None
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _to_int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _to_float(value: Any) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out == out else None  # NaN -> None


def _first(mapping: Mapping[str, Any], *keys: str) -> Any:
    """按顺序取第一个存在的键（兼容原始列名与已规范化字段名）。"""
    for key in keys:
        if key in mapping:
            return mapping[key]
    return None


def normalize_row(row: Any) -> dict[str, Any] | None:
    """把一行 chat_usage 记录规范化为纯 dict；缺少可解析时间返回 None。

    兼容原始数据库列名（``token_input_other`` 等）与已规范化字段名
    （``input_other`` 等），可重复调用。
    """
    mapping: Mapping[str, Any] | None = None
    if isinstance(row, Mapping):
        mapping = row
    else:
        raw = getattr(row, "_mapping", None)
        if isinstance(raw, Mapping):
            mapping = raw
    if mapping is None:
        return None
    created = ensure_utc(mapping.get("created_at"))
    if created is None:
        return None
    return {
        "created_at": created,
        "umo": str(mapping.get("umo") or "").strip(),
        "plugin_id": str(mapping.get("plugin_id") or "").strip(),
        "provider_id": str(mapping.get("provider_id") or "").strip(),
        "provider_model": str(mapping.get("provider_model") or "").strip(),
        "status": str(mapping.get("status") or "").strip().lower(),
        "input_other": _to_int(_first(mapping, "token_input_other", "input_other")),
        "input_cached": _to_int(_first(mapping, "token_input_cached", "input_cached")),
        "output": _to_int(_first(mapping, "token_output", "output")),
        "duration": _to_float(mapping.get("duration")),
        "is_request": bool(mapping.get("is_request", True)),
    }


def normalize_rows(rows: Iterable[Any] | None) -> list[dict[str, Any]]:
    """批量规范化；丢弃无法解析时间的记录。"""
    out: list[dict[str, Any]] = []
    for row in rows or []:
        rec = normalize_row(row)
        if rec is not None:
            out.append(rec)
    return out


def local_day_bounds(now: datetime | None = None) -> dict[str, datetime]:
    """返回本地时区下的统计周期边界（均为 aware datetime）。

    * ``today_start``：今天 00:00；
    * ``yesterday_start``：昨天 00:00；
    * ``week_start``：7 个完整自然日前的 00:00（不含今天，用于「近 7 天」）。
    """
    tz = (now.tzinfo if now is not None else None) or (
        datetime.now().astimezone().tzinfo or UTC
    )
    now_local = (now or datetime.now()).astimezone(tz)
    today_start = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    return {
        "now": now_local,
        "today_start": today_start,
        "yesterday_start": today_start - timedelta(days=1),
        "week_start": today_start - timedelta(days=7),
    }


def _blank_acc() -> dict[str, Any]:
    return {
        "calls": 0,
        "success": 0,
        "input_other": 0,
        "input_cached": 0,
        "output": 0,
        "duration_sum": 0.0,
        "duration_count": 0,
    }


def _acc_add(acc: dict[str, Any], rec: dict[str, Any]) -> None:
    acc["calls"] += 1
    if rec["status"] in SUCCESS_STATUSES:
        acc["success"] += 1
    acc["input_other"] += rec["input_other"]
    acc["input_cached"] += rec["input_cached"]
    acc["output"] += rec["output"]
    duration = rec.get("duration")
    if isinstance(duration, float) and duration > 0:
        acc["duration_sum"] += duration
        acc["duration_count"] += 1


def _acc_total(acc: dict[str, Any]) -> int:
    return int(acc["input_other"]) + int(acc["input_cached"]) + int(acc["output"])


def _finish_summary(acc: dict[str, Any]) -> dict[str, Any]:
    input_other = int(acc["input_other"])
    input_cached = int(acc["input_cached"])
    output = int(acc["output"])
    input_total = input_other + input_cached
    total = input_total + output
    duration_count = int(acc["duration_count"])
    return {
        "calls": int(acc["calls"]),
        "success": int(acc["success"]),
        "input_other": input_other,
        "input_cached": input_cached,
        "input": input_total,
        "output": output,
        "total": total,
        "cache_hit_rate": (input_cached / input_total) if input_total else None,
        "avg_duration": (
            (float(acc["duration_sum"]) / duration_count) if duration_count else None
        ),
    }


def _item(acc: dict[str, Any], **extra: Any) -> dict[str, Any]:
    out: dict[str, Any] = {
        **extra,
        "calls": int(acc["calls"]),
        "success": int(acc["success"]),
        "input": int(acc["input_other"]) + int(acc["input_cached"]),
        "input_other": int(acc["input_other"]),
        "input_cached": int(acc["input_cached"]),
        "output": int(acc["output"]),
        "total": _acc_total(acc),
    }
    return out


def summarize_usage(
    rows: Iterable[Any] | None,
    *,
    start: datetime | None = None,
    end: datetime | None = None,
    top_sessions: int = 5,
    top_plugins: int = 5,
) -> dict[str, Any]:
    """按时间范围聚合用量明细（左闭右开 ``[start, end)``）。

    Returns:
        含总量、缓存命中率、按模型（``models``）、按会话（``sessions``）与
        按插件（``plugins``）排名的 dict；会话 / 插件仅保留前 N 项。
    """
    start_utc = start.astimezone(UTC) if start is not None else None
    end_utc = end.astimezone(UTC) if end is not None else None
    total_acc = _blank_acc()
    models: dict[str, dict[str, Any]] = {}
    sessions: dict[str, dict[str, Any]] = {}
    plugins: dict[str, dict[str, Any]] = {}
    for rec in normalize_rows(rows):
        created: datetime = rec["created_at"]
        if start_utc is not None and created < start_utc:
            continue
        if end_utc is not None and created >= end_utc:
            continue
        _acc_add(total_acc, rec)
        model_name = rec["provider_id"] or rec["provider_model"]
        model_acc = models.setdefault(model_name, _blank_acc())
        _acc_add(model_acc, rec)
        session_name = rec["umo"]
        session_acc = sessions.setdefault(session_name, _blank_acc())
        _acc_add(session_acc, rec)
        plugin_name = rec["plugin_id"]
        plugin_acc = plugins.setdefault(plugin_name, _blank_acc())
        _acc_add(plugin_acc, rec)

    summary = _finish_summary(total_acc)
    model_items = [
        _item(acc, name=name, provider_id=name) for name, acc in models.items()
    ]
    model_items.sort(
        key=lambda item: (-int(item["total"]), -int(item["calls"]), str(item["name"]))
    )
    session_items = [_item(acc, name=name) for name, acc in sessions.items()]
    session_items.sort(
        key=lambda item: (-int(item["total"]), -int(item["calls"]), str(item["name"]))
    )
    plugin_items = [_item(acc, name=name) for name, acc in plugins.items()]
    plugin_items.sort(
        key=lambda item: (-int(item["total"]), -int(item["calls"]), str(item["name"]))
    )
    summary["models"] = model_items
    summary["sessions"] = session_items[: max(0, top_sessions)]
    summary["sessions_total"] = len(session_items)
    summary["plugins"] = plugin_items[: max(0, top_plugins)]
    summary["plugins_total"] = len(plugin_items)
    return summary


def aggregate_ranges(
    rows: Iterable[Any] | None,
    *,
    now: datetime | None = None,
    top_sessions: int = 5,
    top_plugins: int = 5,
) -> dict[str, dict[str, Any]]:
    """一次性算出今日 / 昨日 / 近 7 天三个统计周期的汇总。"""
    bounds = local_day_bounds(now)
    records = normalize_rows(rows)
    return {
        "today": summarize_usage(
            records,
            start=bounds["today_start"],
            end=bounds["now"],
            top_sessions=top_sessions,
            top_plugins=top_plugins,
        ),
        "yesterday": summarize_usage(
            records,
            start=bounds["yesterday_start"],
            end=bounds["today_start"],
            top_sessions=top_sessions,
            top_plugins=top_plugins,
        ),
        "week": summarize_usage(
            records,
            start=bounds["week_start"],
            end=bounds["today_start"],
            top_sessions=top_sessions,
            top_plugins=top_plugins,
        ),
    }


def fmt_tokens(value: Any) -> str:
    """整数 token 数加千分位。"""
    try:
        return f"{int(value or 0):,}"
    except (TypeError, ValueError):
        return "0"


def fmt_rate(rate: Any) -> str:
    """把 0..1 的比例格式化为百分比；None 用 ``—``。"""
    if rate is None:
        return "—"
    try:
        return f"{float(rate) * 100:.1f}%"
    except (TypeError, ValueError):
        return "—"


def short_name(name: Any, limit: int = 48) -> str:
    """过长名称（如完整 umo）截断显示。"""
    text = str(name or "").strip()
    if limit <= 0 or len(text) <= limit:
        return text
    return text[: max(1, limit - 1)] + "…"


_SPACE_RE = re.compile(r"\s+")


def clean_label(name: Any, limit: int = 48) -> str:
    """压缩空白并截断，避免会话来源名里的换行破坏排版。"""
    text = _SPACE_RE.sub(" ", str(name or "")).strip()
    return short_name(text, limit)
