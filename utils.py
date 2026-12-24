"""纯工具函数（无 AstrBot 依赖），供 main / mixins / store 共用。

从 main.py 抽出，保持行为完全一致；命名沿用原下划线风格，
以便 main.py 以 `from .utils import ...` 原名重导出。
"""

from __future__ import annotations

import hashlib
import re
import time
from datetime import datetime
from datetime import timedelta
from typing import Any

PLUGIN_NAME = "astrbot_plugin_qq_watchdog"
# 官方 KV 存储（Star 继承的 PluginKVStoreMixin）中绑定记录的 key。
_KV_BINDINGS_KEY = "watchdog.bindings"
# 用户输入的敏感值只以 MD5 摘要形式存放，绝不写入原值。
_KV_SECRET_FP_KEY = "watchdog.secret_fingerprint"
# 未送达告警队列最长保留时长（秒）：超过后不再补发。
_UNDELIVERED_TTL = 24 * 3600
# 统计按天保留天数（掉线/恢复计数与目标桶都按此裁剪）。
STATS_DAY_RETENTION_DAYS = 60
# 目标统计桶硬上限：超出后淘汰非活跃的最旧目标，防历史目标堆积。
MAX_TARGET_BUCKETS = 64
# 渠道最近测试结果保留天数：超过后加载/写入时自动清理。
CHANNEL_TEST_RETENTION_DAYS = 30
# 通知渠道目录（key, 展示名）；顺序用于看板展示、配置选项与帮助文案。
CHANNEL_CATALOG: tuple[tuple[str, str], ...] = (
    ("platform", "平台会话"),
    ("email", "邮件"),
    ("webhook", "Webhook"),
    ("wecom", "企业微信"),
    ("dingtalk", "钉钉"),
    ("bark", "Bark"),
    ("serverchan", "Server酱"),
    ("telegram", "Telegram"),
)
# 渠道展示名英文映射（看板/设置页按 locale 输出时使用）。
CHANNEL_LABELS_EN: dict[str, str] = {
    "platform": "Platform session",
    "email": "Email",
    "webhook": "Webhook",
    "wecom": "WeCom",
    "dingtalk": "DingTalk",
    "bark": "Bark",
    "serverchan": "ServerChan",
    "telegram": "Telegram",
}
# 命令与看板里的渠道别名（含中文名）。
CHANNEL_ALIASES: dict[str, str] = {
    "mail": "email",
    "邮件": "email",
    "平台": "platform",
    "企业微信": "wecom",
    "钉钉": "dingtalk",
    "server酱": "serverchan",
    "电报": "telegram",
    "tg": "telegram",
}


def normalize_channel_name(channel: str) -> str:
    """把命令/看板里的渠道名归一化为目录 key（未知值原样返回小写）。"""
    raw = str(channel or "").strip().lower()
    return CHANNEL_ALIASES.get(raw, raw)


def is_english_locale(locale: str | None) -> bool:
    """判断 locale 是否为英文（en / en-US / en_US 等）。"""
    return str(locale or "").strip().lower().replace("_", "-").startswith("en")


def channel_label(key: str, locale: str | None = "zh-CN") -> str:
    """返回渠道展示名：英文 locale 用英文名，其余用中文目录名。"""
    if is_english_locale(locale):
        return CHANNEL_LABELS_EN.get(key, key)
    return dict(CHANNEL_CATALOG).get(key, key)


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


_MAINT_WINDOW_RE = re.compile(
    r"^(?:(\d{4})-)?(\d{1,2})-(\d{1,2})\s+(\d{1,2}):(\d{2})\s*(?:-|~|—|至)\s*"
    r"(?:(?:(\d{4})-)?(\d{1,2})-(\d{1,2})\s+)?(\d{1,2}):(\d{2})$"
)


def _local_naive(now: datetime | None = None) -> datetime:
    """返回本地无时区 datetime，便于与解析出的维护窗口直接比较。"""
    if now is None:
        return datetime.now()
    if now.tzinfo is not None:
        return now.astimezone().replace(tzinfo=None)
    return now


def _parse_maintenance_windows(
    raw: Any, now: datetime | None = None
) -> tuple[list[tuple[datetime, datetime]], list[str]]:
    """解析计划维护窗口配置，返回 (窗口列表, 非法片段列表)。

    每行/逗号/分号分隔一条，支持：
        * ``YYYY-MM-DD HH:MM-HH:MM``（同日，结束 <= 开始视为次日）
        * ``MM-DD HH:MM-HH:MM``（年份取当前年，可跨午夜到次日）
        * ``YYYY-MM-DD HH:MM - YYYY-MM-DD HH:MM``（显式起止日期时间）
    非法条目跳过，不影响其他合法条目。
    """
    text = str(raw or "").strip()
    if not text:
        return [], []
    base_now = _local_naive(now)
    windows: list[tuple[datetime, datetime]] = []
    errors: list[str] = []
    for part in re.split(r"[\n,，;；]+", text):
        item = part.strip()
        if not item:
            continue
        m = _MAINT_WINDOW_RE.match(item)
        if not m:
            errors.append(item)
            continue
        try:
            start_year = int(m.group(1) or base_now.year)
            start = datetime(
                start_year,
                int(m.group(2)),
                int(m.group(3)),
                int(m.group(4)),
                int(m.group(5)),
            )
            if m.group(7) is not None:
                end_year = int(m.group(6) or start.year)
                end = datetime(
                    end_year,
                    int(m.group(7)),
                    int(m.group(8)),
                    int(m.group(9)),
                    int(m.group(10)),
                )
                if end <= start and m.group(6) is None:
                    # 省略结束年份且跨年：按次年处理。
                    end = end.replace(year=end.year + 1)
            else:
                end = start.replace(hour=int(m.group(9)), minute=int(m.group(10)))
                if end <= start:
                    end += timedelta(days=1)
            if end <= start:
                errors.append(item)
                continue
            windows.append((start, end))
        except ValueError:
            errors.append(item)
    return windows, errors


def _maintenance_state(
    raw: Any, now: datetime | None = None
) -> tuple[bool, datetime | None]:
    """当前是否处于某个计划维护窗口内；返回 (是否生效, 最近结束时间)。"""
    base_now = _local_naive(now)
    windows, _errors = _parse_maintenance_windows(raw, base_now)
    active_until: datetime | None = None
    for start, end in windows:
        if start <= base_now < end:
            if active_until is None or end > active_until:
                active_until = end
    return (active_until is not None), active_until


def _maintenance_config_error(raw: Any, now: datetime | None = None) -> str:
    """检查维护窗口配置格式，返回第一个非法片段（空串表示合法）。"""
    _windows, errors = _parse_maintenance_windows(raw, now)
    return errors[0] if errors else ""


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


def prune_channel_tests(
    raw: Any,
    known_channels: set[str] | None = None,
    now: float | None = None,
) -> dict[str, dict[str, Any]]:
    """清洗渠道测试结果：只保留合法渠道、结构正确的条目与未过期记录。"""
    if not isinstance(raw, dict):
        return {}
    known = known_channels if known_channels is not None else set()
    now_ts = time.time() if now is None else float(now)
    cutoff = now_ts - CHANNEL_TEST_RETENTION_DAYS * 86400
    cleaned: dict[str, dict[str, Any]] = {}
    for key, item in raw.items():
        if not isinstance(key, str) or not isinstance(item, dict):
            continue
        if known and key not in known:
            continue
        try:
            ts = float(item.get("ts", 0) or 0)
        except (TypeError, ValueError):
            continue
        if ts <= 0 or ts < cutoff:
            continue
        delivered = (
            [str(x) for x in item.get("delivered", []) if isinstance(x, str)]
            if isinstance(item.get("delivered"), list)
            else []
        )
        failed = (
            [str(x) for x in item.get("failed", []) if isinstance(x, str)]
            if isinstance(item.get("failed"), list)
            else []
        )
        cleaned[key] = {
            "ts": ts,
            "ok": bool(item.get("ok")),
            "delivered": delivered,
            "failed": failed,
        }
    return cleaned


def _metrics_label(value: Any) -> str:
    """转义 Prometheus 标签值。"""
    return str(value).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def format_bytes(value: Any, *, per_second: bool = False) -> str:
    """把字节数格式化为可读大小（1024 进制，保留 1 位小数；非法值按 0 处理）。"""
    try:
        size = max(0.0, float(value or 0))
    except (TypeError, ValueError):
        size = 0.0
    units = ("B", "KB", "MB", "GB", "TB")
    idx = 0
    while size >= 1024 and idx < len(units) - 1:
        size /= 1024
        idx += 1
    text = f"{int(size)} {units[idx]}" if idx == 0 else f"{size:.1f} {units[idx]}"
    return f"{text}/s" if per_second else text
