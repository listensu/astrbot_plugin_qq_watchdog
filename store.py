"""状态/事件/绑定关系持久化（FR-7）。

按开发原则，所有数据写入 data/（实际由 StarTools.get_data_dir 提供，
即 data/plugin_data/astrbot_plugin_qq_watchdog/），不写插件自身目录。
本模块只接受一个目录路径，不依赖 AstrBot，便于单元测试。

文件：
    state.json   —— 状态机快照 + UMO 绑定 + 最近 N 条事件日志（含未送达告警）
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

MAX_EVENTS = 100


class WatchStore:
    """轻量级 JSON 文件存储。

    写入采用"临时文件 + 替换"方式，避免中途崩溃留下半个 JSON。
    """

    def __init__(self, data_dir: str | Path, filename: str = "state.json") -> None:
        self.data_dir = Path(data_dir)
        self.path = self.data_dir / filename
        self.data_dir.mkdir(parents=True, exist_ok=True)

    def load(self) -> dict[str, Any]:
        """读取完整状态字典；文件不存在或损坏时返回带默认结构的字典。"""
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

    def save(self, data: dict[str, Any]) -> None:
        """原子写入状态字典。"""
        tmp = self.path.with_suffix(".json.tmp")
        try:
            with tmp.open("w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            tmp.replace(self.path)
        except OSError:
            # 落盘失败不应导致插件崩溃（FR-8.1）。
            pass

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

    def clear_undelivered(self) -> None:
        data = self.load()
        data["undelivered"] = []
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
        data = self.load()
        data["stats"] = stats if isinstance(stats, dict) else {}
        self.save(data)

    def get_meta(self) -> dict[str, Any]:
        """读取插件元数据键值（每日摘要日期、群事件缓存等小状态）。"""
        meta = self.load().get("meta")
        return meta if isinstance(meta, dict) else {}

    def set_meta(self, meta: dict[str, Any]) -> None:
        data = self.load()
        data["meta"] = meta if isinstance(meta, dict) else {}
        self.save(data)

    def get_states(self) -> dict[str, Any]:
        """读取多目标状态快照表（target -> snapshot）。"""
        states = self.load().get("states")
        return states if isinstance(states, dict) else {}

    def set_states(self, states: dict[str, Any]) -> None:
        data = self.load()
        data["states"] = states if isinstance(states, dict) else {}
        self.save(data)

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
            "secret_fingerprint": "",
        }
