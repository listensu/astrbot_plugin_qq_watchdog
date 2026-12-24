"""状态/事件/绑定关系持久化（FR-7）。

按开发原则，所有数据写入 data/（实际由 StarTools.get_data_dir 提供，
即 data/plugin_data/astrbot_plugin_qq_watchdog/），不写插件自身目录。
本模块只接受一个目录路径，不依赖 AstrBot，便于单元测试。

文件：
    state.json   —— 状态机快照 + UMO 绑定 + 最近 N 条事件日志（含未送达告警）

性能约定：
    * 读取走实例内存缓存，同一实例内反复读不再读盘。
    * JSON 紧凑序列化（无 indent），体积与序列化开销都更小。
    * 状态/绑定/事件/未送达等关键写入立即落盘（原子替换）；
      set_stats / set_meta 等高频簿记只标脏，由 flush() 统一落盘
      （探活周期结束、插件退出时调用）；崩溃最多丢一轮簿记，不影响告警。
"""

from __future__ import annotations

import copy
import json
import time
from pathlib import Path
from typing import Any

from .utils import (
    MAX_TARGET_BUCKETS,
    STATS_DAY_RETENTION_DAYS,
    _day_key,
)

MAX_EVENTS = 100


def prune_stats(
    stats: dict[str, Any],
    active_targets: set[str] | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """清理统计字典：统一裁剪过期天、丢弃失效目标桶、限制桶总数。

    * 每个目标桶的 days 只保留最近 STATS_DAY_RETENTION_DAYS 天（含非活跃桶，
      否则换目标后旧桶会永久滞留全部历史天）。
    * 非活跃且已无近期天数据的目标桶整桶丢弃。
    * 目标桶总数超过 MAX_TARGET_BUCKETS 时，按最近活动时间淘汰非活跃的最旧桶。
    """
    now = time.time() if now is None else now
    cutoff = _day_key(now - STATS_DAY_RETENTION_DAYS * 86400)
    active = active_targets or set()
    buckets = stats.get("targets")
    if not isinstance(buckets, dict):
        return stats
    for target in list(buckets):
        bucket = buckets.get(target)
        if not isinstance(bucket, dict):
            buckets.pop(target, None)
            continue
        days = bucket.get("days")
        if isinstance(days, dict):
            bucket["days"] = {
                k: v for k, v in days.items() if isinstance(k, str) and k >= cutoff
            }
        if target not in active and not bucket.get("days"):
            buckets.pop(target, None)
    if len(buckets) > MAX_TARGET_BUCKETS:

        def _last_active(item: tuple[str, Any]) -> float:
            b = item[1]
            return max(
                float(b.get("last_recover_ts") or 0.0),
                float(b.get("last_offline_ts") or 0.0),
            )

        droppable = sorted(
            ((k, v) for k, v in buckets.items() if k not in active),
            key=_last_active,
        )
        excess = len(buckets) - MAX_TARGET_BUCKETS
        for target, _ in droppable[:excess]:
            buckets.pop(target, None)
    stats["targets"] = buckets
    return stats


class WatchStore:
    """轻量级 JSON 文件存储。

    写入采用"临时文件 + 替换"方式，避免中途崩溃留下半个 JSON。
    同一实例内读取走内存缓存；load() 返回副本，调用方改完再 save()，
    语义与旧版（每次 load 读盘）一致。
    """

    def __init__(self, data_dir: str | Path, filename: str = "state.json") -> None:
        self.data_dir = Path(data_dir)
        self.path = self.data_dir / filename
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._cache: dict[str, Any] | None = None
        self._dirty = False

    def load(self) -> dict[str, Any]:
        """读取完整状态字典；文件不存在或损坏时返回带默认结构的字典。"""
        if self._cache is None:
            self._cache = self._read_disk()
        return copy.deepcopy(self._cache)

    def save(self, data: dict[str, Any]) -> None:
        """原子写入状态字典（立即落盘）。"""
        self._cache = copy.deepcopy(data)
        self._write_disk(self._cache)
        self._dirty = False

    def save_deferred(self, data: dict[str, Any]) -> None:
        """更新缓存并标脏，等 flush() 再落盘（用于高频簿记）。"""
        self._cache = copy.deepcopy(data)
        self._dirty = True

    def flush(self) -> None:
        """把延迟写入的改动落盘；无脏数据时是空操作。"""
        if not self._dirty or self._cache is None:
            return
        self._write_disk(self._cache)
        self._dirty = False

    # ---- 便捷方法 ----

    def get_state(self) -> dict[str, Any]:
        return self.load().get("state", {})

    def set_state(self, state: dict[str, Any]) -> None:
        data = self.load()
        data["state"] = state
        self.save(data)

    def get_bindings(self) -> dict[str, str]:
        bindings = self.load().get("bindings", {})
        return bindings if isinstance(bindings, dict) else {}

    def set_binding(self, channel: str, umo: str) -> None:
        data = self.load()
        bindings = data.get("bindings")
        if not isinstance(bindings, dict):
            bindings = {}
        bindings[channel] = umo
        data["bindings"] = bindings
        self.save(data)

    def get_secret_fingerprint(self) -> str:
        """读取已存的 MD5 指纹（KV 不可用时的回退路径）。"""
        fp = self.load().get("secret_fingerprint", "")
        return fp if isinstance(fp, str) else ""

    def set_secret_fingerprint(self, fingerprint: str) -> None:
        """只写入 32 位摘要，绝不写入用户输入原值。"""
        data = self.load()
        data["secret_fingerprint"] = fingerprint
        self.save(data)

    def append_event(self, event: dict[str, Any]) -> None:
        """追加一条事件日志，保留最近 MAX_EVENTS 条。"""
        data = self.load()
        events = data.get("events")
        if not isinstance(events, list):
            events = []
        event = dict(event)
        event.setdefault("ts", time.time())
        events.append(event)
        data["events"] = events[-MAX_EVENTS:]
        self.save(data)

    def pending_undelivered(self) -> list[dict[str, Any]]:
        """读取未送达告警队列（P1 补发用）。"""
        data = self.load()
        items = data.get("undelivered", [])
        return items if isinstance(items, list) else []

    def add_undelivered(self, alert: dict[str, Any]) -> None:
        data = self.load()
        items = data.get("undelivered")
        if not isinstance(items, list):
            items = []
        items.append(alert)
        data["undelivered"] = items[-MAX_EVENTS:]
        self.save(data)

    def set_undelivered(self, items: list[dict[str, Any]]) -> None:
        """整体写回未送达告警队列（补发后保留仍失败的条目）。"""
        data = self.load()
        data["undelivered"] = list(items)[-MAX_EVENTS:]
        self.save(data)

    def get_stats(self) -> dict[str, Any]:
        """读取按天聚合的掉线/恢复统计（供 /wd_stats）。"""
        stats = self.load().get("stats")
        return stats if isinstance(stats, dict) else {}

    def set_stats(self, stats: dict[str, Any]) -> None:
        """写入统计（延迟落盘：统计为近似簿记，崩溃丢一轮可接受）。"""
        data = self.load()
        data["stats"] = stats if isinstance(stats, dict) else {}
        self.save_deferred(data)

    def get_meta(self) -> dict[str, Any]:
        """读取插件元数据键值（每日摘要日期、群事件缓存等小状态）。"""
        meta = self.load().get("meta")
        return meta if isinstance(meta, dict) else {}

    def set_meta(self, meta: dict[str, Any]) -> None:
        """写入元数据（延迟落盘：内容为可重建的簿记/缓存）。"""
        data = self.load()
        data["meta"] = meta if isinstance(meta, dict) else {}
        self.save_deferred(data)

    def get_states(self) -> dict[str, Any]:
        """读取多目标状态快照表（target -> snapshot）。"""
        states = self.load().get("states")
        return states if isinstance(states, dict) else {}

    def set_states(self, states: dict[str, Any]) -> None:
        data = self.load()
        data["states"] = states if isinstance(states, dict) else {}
        self.save(data)

    def get_channel_tests(self) -> dict[str, Any]:
        """读取最近一次单渠道测试结果（重启后看板「最近测试」仍可显示）。"""
        tests = self.load().get("channel_tests")
        return tests if isinstance(tests, dict) else {}

    def set_channel_tests(self, results: dict[str, Any]) -> None:
        """写入渠道测试结果（立即落盘；结果很小且用户会直接看）。"""
        data = self.load()
        data["channel_tests"] = results if isinstance(results, dict) else {}
        self.save(data)

    def _read_disk(self) -> dict[str, Any]:
        if not self.path.exists():
            return self._empty()
        try:
            with self.path.open("r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return self._empty()
        except (OSError, ValueError):
            return self._empty()
        # 补全缺失键，兼容旧版本文件。
        base = self._empty()
        base.update(data)
        return base

    def _write_disk(self, data: dict[str, Any]) -> None:
        """原子写入状态字典；紧凑 JSON（无缩进），省体积与序列化开销。"""
        tmp = self.path.with_suffix(".json.tmp")
        try:
            with tmp.open("w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
            tmp.replace(self.path)
        except OSError:
            # 落盘失败不应导致插件崩溃（FR-8.1）。
            pass

    @staticmethod
    def _empty() -> dict[str, Any]:
        return {
            "state": {},
            "states": {},
            "bindings": {},
            "events": [],
            "undelivered": [],
            "stats": {},
            "meta": {},
            "channel_tests": {},
            "secret_fingerprint": "",
        }
