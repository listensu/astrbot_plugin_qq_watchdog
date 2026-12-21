"""服务器与进程运行状态采集（看板「服务器状态」与 Prometheus 指标共用）。

数值口径对齐 AstrBot 官方 StatService（``astrbot/dashboard/services/stat_service.py``）：
CPU / 内存 / 磁盘 / 进程均取自 psutil。psutil 是 AstrBot 的必装依赖
（``psutil>=5.8.0,<7.2.0``），缺失时降级为 ``available=False``，不影响看板其他功能。

采样全部使用非阻塞模式（``interval=None``）：构造时预热基线，之后每次读取
「距上次调用的平均值」，不在事件循环里 sleep 等待，避免看板每 10 秒轮询卡顿。
"""

from __future__ import annotations

import os
import platform
import time
from collections import deque
from pathlib import Path
from typing import Any

try:  # AstrBot 依赖清单已含 psutil；独立环境缺失时降级
    import psutil
except Exception:  # noqa: BLE001 - 任何导入异常都视为不可用
    psutil = None  # type: ignore[assignment]

# 负载均值仅 Linux / macOS 提供（Windows 无 os.getloadavg）。
_LOAD_AVG_PLATFORMS = ("Linux", "Darwin")
# 看板趋势图保留的最近采样点数（按 30s 探活周期约 2 小时）。
HISTORY_MAX_POINTS = 240


def _round1(value: Any) -> float:
    """安全保留 1 位小数；异常值回退 0.0。"""
    try:
        return round(float(value), 1)
    except (TypeError, ValueError):
        return 0.0


def _as_dict(value: Any) -> dict[str, Any]:
    """把可能是 dict 的快照字段统一转成 dict。"""
    return value if isinstance(value, dict) else {}


def get_load_avg() -> list[float] | None:
    """返回 1/5/15 分钟负载均值；非 Linux/macOS 或不可用时返回 None。"""
    if platform.system() not in _LOAD_AVG_PLATFORMS:
        return None
    getter = getattr(os, "getloadavg", None)
    if not callable(getter):
        return None
    try:
        return [round(float(x), 2) for x in getter()]
    except OSError:
        return None


class SystemSampler:
    """采集服务器/进程指标；网络速率依赖前后两次采样间隔。"""

    def __init__(self, data_path: str | Path) -> None:
        # 磁盘统计取 AstrBot 数据目录所在分区（与框架 StatService 一致）。
        self._data_path = str(data_path)
        # 上一次网络采样：(时间戳, 累计发送字节, 累计接收字节)。
        self._net_prev: tuple[float, int, int] | None = None
        self._primed = False
        # 最近若干次采样点（内存环形缓冲，供看板趋势图使用）。
        self._history: deque[dict[str, Any]] = deque(maxlen=HISTORY_MAX_POINTS)
        if psutil is not None:
            self.prime()

    def prime(self) -> None:
        """预热 CPU 采样基线（psutil 首次 ``cpu_percent`` 恒为 0.0）。"""
        if psutil is None or self._primed:
            return
        try:
            psutil.cpu_percent(interval=None)
            psutil.Process().cpu_percent(interval=None)
            self._primed = True
        except Exception:  # noqa: BLE001 - 预热失败不致命，后续采样照常尝试
            self._primed = False

    def collect(self, *, record: bool = False) -> dict[str, Any]:
        """采集一次全部指标；psutil 缺失或异常时返回 ``available=False``。

        record=True 时额外把精简采样点记入看板趋势历史（仅主监控循环使用）。
        """
        if psutil is None:
            return {"available": False, "reason": "psutil 不可用"}
        if not self._primed:
            self.prime()
        now = time.time()
        try:
            cpu = self._cpu_section()
            memory = self._memory_section()
            disk = self._disk_section()
            process = self._process_section(now)
            system = self._system_section(now)
            net = self._net_section(now)
        except Exception as exc:  # noqa: BLE001 - 采集失败降级，不影响看板主功能
            return {"available": False, "reason": str(exc)}
        result: dict[str, Any] = {
            "available": True,
            "collected_at": now,
            "cpu": cpu,
            "memory": memory,
            "disk": disk,
            "process": process,
            "system": system,
            "net": net,
            "plugin": {
                "data_path": self._data_path,
                "data_bytes": self.data_usage_bytes(),
            },
        }
        if record:
            self._append_history(result)
        return result

    def _append_history(self, snapshot: dict[str, Any]) -> None:
        """把一次成功采集压缩成趋势点写入环形缓冲。"""
        if not snapshot.get("available"):
            return
        cpu = _as_dict(snapshot.get("cpu"))
        memory = _as_dict(snapshot.get("memory"))
        disk = _as_dict(snapshot.get("disk"))
        process = _as_dict(snapshot.get("process"))
        net = _as_dict(snapshot.get("net"))
        self._history.append(
            {
                "ts": _round1(snapshot.get("collected_at") or time.time()),
                "cpu": _round1(cpu.get("percent")),
                "memory": _round1(memory.get("percent")),
                "disk": _round1(disk.get("percent")),
                "process_cpu": _round1(process.get("cpu_percent")),
                "process_rss_bytes": int(process.get("rss_bytes") or 0),
                "net_sent_rate_bps": net.get("sent_rate_bps"),
                "net_recv_rate_bps": net.get("recv_rate_bps"),
            }
        )

    def sample_history(self) -> dict[str, Any]:
        """采集一次并记入趋势历史（返回本次快照，异常时降级）。"""
        return self.collect(record=True)

    def history(self) -> list[dict[str, Any]]:
        """返回趋势历史副本（按时间升序）。"""
        return [dict(point) for point in self._history]

    def data_usage_bytes(self) -> int:
        """插件数据目录占用字节数（递归求和；目录不存在或读取失败返回 0）。"""
        root = Path(self._data_path)
        total = 0
        try:
            if not root.is_dir():
                return 0
            for path in root.rglob("*"):
                try:
                    if path.is_file():
                        total += path.stat().st_size
                except OSError:
                    continue
        except OSError:
            return 0
        return total

    def _cpu_section(self) -> dict[str, Any]:
        return {
            "percent": _round1(psutil.cpu_percent(interval=None)),
            "count": int(psutil.cpu_count() or 0),
            "load_avg": get_load_avg(),
        }

    def _memory_section(self) -> dict[str, Any]:
        mem = psutil.virtual_memory()
        total = int(mem.total)
        available = int(getattr(mem, "available", 0))
        section: dict[str, Any] = {
            "used_bytes": max(0, total - available),
            "total_bytes": total,
            "percent": _round1(mem.percent),
            "swap_used_bytes": 0,
            "swap_total_bytes": 0,
            "swap_percent": 0.0,
        }
        try:
            swap = psutil.swap_memory()
            section["swap_used_bytes"] = int(swap.used)
            section["swap_total_bytes"] = int(swap.total)
            section["swap_percent"] = _round1(swap.percent)
        except Exception:  # noqa: BLE001 - 部分系统无 swap 信息
            pass
        return section

    def _disk_section(self) -> dict[str, Any] | None:
        try:
            # psutil 的 Windows 扩展要求 str 而非 Path（与框架 StatService 注释一致）。
            usage = psutil.disk_usage(self._data_path)
        except OSError:
            try:
                usage = psutil.disk_usage(os.getcwd())
            except OSError:
                return None
        return {
            "path": self._data_path,
            "used_bytes": int(usage.used),
            "total_bytes": int(usage.total),
            "free_bytes": int(usage.free),
            "percent": _round1(usage.percent),
        }

    def _process_section(self, now: float) -> dict[str, Any]:
        proc = psutil.Process()
        try:
            raw_cpu = float(proc.cpu_percent(interval=None))
        except Exception:  # noqa: BLE001
            raw_cpu = 0.0
        # 与框架 StatService 口径一致：单进程 CPU% ÷ 核心数 = 占整机比例。
        cpu_count = max(1, int(psutil.cpu_count() or 1))
        try:
            start_time = float(proc.create_time())
        except Exception:  # noqa: BLE001
            start_time = float(getattr(psutil, "boot_time", lambda: now)())
        return {
            "pid": int(proc.pid),
            "rss_bytes": int(proc.memory_info().rss),
            "cpu_percent": _round1(raw_cpu / cpu_count),
            "threads": int(proc.num_threads()),
            "start_time": start_time,
            "uptime_seconds": max(0, int(now - start_time)),
        }

    def _system_section(self, now: float) -> dict[str, Any]:
        try:
            boot_time = float(psutil.boot_time())
            uptime = max(0, int(now - boot_time))
        except Exception:  # noqa: BLE001
            boot_time = 0.0
            uptime = 0
        return {
            "hostname": platform.node() or "",
            "platform": f"{platform.system()} {platform.release()}".strip(),
            "python": platform.python_version(),
            "boot_time": boot_time,
            "uptime_seconds": uptime,
        }

    def _net_section(self, now: float) -> dict[str, Any]:
        counters = psutil.net_io_counters()
        sent = int(counters.bytes_sent)
        recv = int(counters.bytes_recv)
        sent_rate: float | None = None
        recv_rate: float | None = None
        if self._net_prev is not None:
            prev_ts, prev_sent, prev_recv = self._net_prev
            elapsed = now - prev_ts
            if elapsed > 0:
                # 计数器归零（重启/回绕）按 0 处理，避免出现负速率。
                sent_rate = round(max(0, sent - prev_sent) / elapsed, 1)
                recv_rate = round(max(0, recv - prev_recv) / elapsed, 1)
        self._net_prev = (now, sent, recv)
        return {
            "sent_bytes": sent,
            "recv_bytes": recv,
            "sent_rate_bps": sent_rate,
            "recv_rate_bps": recv_rate,
        }
