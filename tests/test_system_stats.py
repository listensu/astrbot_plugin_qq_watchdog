"""服务器状态采集（看板顶部「服务器状态」+ Prometheus 指标）测试。"""

from __future__ import annotations

import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import astrbot_plugin_qq_watchdog.sysinfo as sysinfo_mod  # noqa: E402
from astrbot.api.star import StarTools  # noqa: E402
from astrbot_plugin_qq_watchdog import sysinfo  # noqa: E402
from astrbot_plugin_qq_watchdog.main import QQWatchdogPlugin  # noqa: E402
from astrbot_plugin_qq_watchdog.sysinfo import SystemSampler  # noqa: E402

_GB = 1024**3
_MB = 1024**2


class _VM:
    total = 16 * _GB
    available = 8 * _GB
    percent = 50.0


class _Swap:
    used = 1 * _GB
    total = 4 * _GB
    percent = 25.0


class _Disk:
    used = 100 * _GB
    total = 200 * _GB
    free = 100 * _GB
    percent = 50.0


class _MemInfo:
    rss = 256 * _MB


class _FakeProc:
    pid = 4321

    def __init__(self) -> None:
        self.cpu_calls: list[object] = []

    def cpu_percent(self, interval=None):
        self.cpu_calls.append(interval)
        return 25.0

    def memory_info(self):
        return _MemInfo()

    def num_threads(self) -> int:
        return 12

    def create_time(self) -> float:
        return 1000.0


class _NetCounters:
    def __init__(self, sent: int, recv: int) -> None:
        self.bytes_sent = sent
        self.bytes_recv = recv


class FakePsutil:
    """可注入时钟/计数器变化的 psutil 替身。"""

    def __init__(self, *, disk_error: Exception | None = None) -> None:
        self.net_sent = 1000
        self.net_recv = 2000
        self.disk_paths: list[object] = []
        self.disk_error = disk_error
        self.cpu_calls: list[object] = []
        self.cpu_count_calls = 0
        self.last_proc: _FakeProc | None = None

    def cpu_percent(self, interval=None):
        self.cpu_calls.append(interval)
        return 12.5

    def cpu_count(self) -> int:
        self.cpu_count_calls += 1
        return 4

    def virtual_memory(self):
        return _VM()

    def swap_memory(self):
        return _Swap()

    def disk_usage(self, path):
        self.disk_paths.append(path)
        if self.disk_error is not None:
            raise self.disk_error
        return _Disk()

    def Process(self):  # noqa: N802 - 对齐 psutil API
        self.last_proc = _FakeProc()
        return self.last_proc

    def boot_time(self) -> float:
        return 500.0

    def net_io_counters(self):
        return _NetCounters(self.net_sent, self.net_recv)


def test_sampler_collects_sections_and_network_rates(tmp_path, monkeypatch) -> None:
    fake = FakePsutil()
    monkeypatch.setattr(sysinfo_mod, "psutil", fake)
    # 固定 load_avg 为 None（模拟 Windows），避免 Linux/macOS CI 上取到真实负载值
    monkeypatch.setattr(sysinfo_mod, "get_load_avg", lambda: None)
    clock = {"now": 2000.0}
    monkeypatch.setattr(sysinfo_mod.time, "time", lambda: clock["now"])

    sampler = SystemSampler(tmp_path)
    first = sampler.collect()
    assert first["available"] is True
    assert first["cpu"] == {"percent": 12.5, "count": 4, "load_avg": None}
    assert first["memory"]["used_bytes"] == 8 * _GB
    assert first["memory"]["total_bytes"] == 16 * _GB
    assert first["memory"]["percent"] == 50.0
    assert first["memory"]["swap_total_bytes"] == 4 * _GB
    assert first["disk"]["path"] == str(tmp_path)
    assert first["disk"]["used_bytes"] == 100 * _GB
    assert first["disk"]["total_bytes"] == 200 * _GB
    assert first["disk"]["free_bytes"] == 100 * _GB
    assert first["disk"]["percent"] == 50.0
    assert fake.disk_paths == [str(tmp_path)]  # Windows 需传 str
    assert first["process"]["pid"] == 4321
    assert first["process"]["rss_bytes"] == 256 * _MB
    assert first["process"]["cpu_percent"] == 6.2  # 25% / 4 核
    assert first["process"]["threads"] == 12
    assert first["process"]["uptime_seconds"] == 1000
    assert first["system"]["boot_time"] == 500.0
    assert first["system"]["uptime_seconds"] == 1500
    assert first["system"]["python"] == sysinfo_mod.platform.python_version()
    assert first["net"] == {
        "sent_bytes": 1000,
        "recv_bytes": 2000,
        "sent_rate_bps": None,
        "recv_rate_bps": None,
    }
    assert fake.cpu_calls and set(fake.cpu_calls) == {None}  # 仅非阻塞采样

    # 第二次采样：间隔 10 秒，收发各增长 → 折算速率
    clock["now"] = 2010.0
    fake.net_sent = 3000  # +2000 / 10s = 200 B/s
    fake.net_recv = 12000  # +10000 / 10s = 1000 B/s
    second = sampler.collect()
    assert second["net"]["sent_rate_bps"] == 200.0
    assert second["net"]["recv_rate_bps"] == 1000.0
    assert second["cpu"]["load_avg"] is None


def test_sampler_counter_reset_clamps_to_zero(tmp_path, monkeypatch) -> None:
    fake = FakePsutil()
    monkeypatch.setattr(sysinfo_mod, "psutil", fake)
    clock = {"now": 100.0}
    monkeypatch.setattr(sysinfo_mod.time, "time", lambda: clock["now"])
    sampler = SystemSampler(tmp_path)
    sampler.collect()
    clock["now"] = 110.0
    fake.net_sent = 10  # 计数器回绕/变小
    fake.net_recv = 5
    res = sampler.collect()
    assert res["net"]["sent_rate_bps"] == 0.0
    assert res["net"]["recv_rate_bps"] == 0.0


def test_sampler_disk_fallback_and_none(tmp_path, monkeypatch) -> None:
    fake = FakePsutil(disk_error=OSError("boom"))
    monkeypatch.setattr(sysinfo_mod, "psutil", fake)
    sampler = SystemSampler(tmp_path)
    res = sampler.collect()
    assert res["available"] is True
    assert res["disk"] is None
    # 先试数据目录，再回退当前工作目录
    assert len(fake.disk_paths) == 2


def test_sampler_unavailable_without_psutil(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(sysinfo_mod, "psutil", None)
    sampler = SystemSampler(tmp_path)
    assert sampler.collect() == {"available": False, "reason": "psutil 不可用"}


def test_load_avg_only_on_linux_or_darwin(monkeypatch) -> None:
    monkeypatch.setattr(sysinfo_mod.platform, "system", lambda: "Windows")
    assert sysinfo.get_load_avg() is None

    monkeypatch.setattr(
        sysinfo_mod.os, "getloadavg", lambda: (1.234, 0.5, 0.256), raising=False
    )
    monkeypatch.setattr(sysinfo_mod.platform, "system", lambda: "Linux")
    assert sysinfo.get_load_avg() == [1.23, 0.5, 0.26]

    monkeypatch.setattr(sysinfo_mod.platform, "system", lambda: "Darwin")
    assert sysinfo.get_load_avg() == [1.23, 0.5, 0.26]


def test_sampler_collect_error_degrades(monkeypatch, tmp_path) -> None:
    class BrokenPsutil(FakePsutil):
        def virtual_memory(self):
            raise RuntimeError("denied")

    monkeypatch.setattr(sysinfo_mod, "psutil", BrokenPsutil())
    sampler = SystemSampler(tmp_path)
    res = sampler.collect()
    assert res["available"] is False
    assert "denied" in res["reason"]


# ----------------------------------------------------------------------
# 看板 payload 与 Prometheus 指标集成
# ----------------------------------------------------------------------


class _FakeContext:
    def __init__(self) -> None:
        self.platform_manager = types.SimpleNamespace(platform_insts=[])
        self.registered_web_apis: list = []

    def register_web_api(self, route, handler, methods, desc) -> None:
        self.registered_web_apis.append((route, handler, methods, desc))


class _FakeConfig(dict):
    def save_config(self) -> None:
        self["_saved"] = True


def _make_plugin(tmp_path, monkeypatch, cfg: dict | None = None):
    monkeypatch.setattr(
        StarTools, "get_data_dir", classmethod(lambda cls, n=None: tmp_path)
    )
    return QQWatchdogPlugin(_FakeContext(), config=_FakeConfig(cfg or {}))


def test_dashboard_payload_includes_system(tmp_path, monkeypatch) -> None:
    p = _make_plugin(tmp_path, monkeypatch)
    payload = p._dashboard_payload()
    system = payload["system"]
    assert system["available"] is True
    assert "cpu" in system and "memory" in system and "process" in system
    assert system["cpu"]["count"] >= 1
    assert system["memory"]["total_bytes"] > 0
    assert system["process"]["pid"] > 0
    assert "sent_bytes" in system["net"]
    # 负载均值：仅 Linux / macOS 返回 3 元列表；Windows 必须为 None
    load_avg = system["cpu"]["load_avg"]
    if sysinfo_mod.platform.system() in ("Linux", "Darwin"):
        assert isinstance(load_avg, list) and len(load_avg) == 3
    else:
        assert load_avg is None


def test_metrics_text_includes_system_gauges(tmp_path, monkeypatch) -> None:
    p = _make_plugin(tmp_path, monkeypatch)
    text = p._metrics_text()
    for name in (
        "astrbot_watchdog_system_cpu_percent",
        "astrbot_watchdog_system_memory_used_bytes",
        "astrbot_watchdog_system_memory_total_bytes",
        "astrbot_watchdog_system_memory_percent",
        "astrbot_watchdog_system_disk_used_bytes",
        "astrbot_watchdog_system_disk_total_bytes",
        "astrbot_watchdog_system_disk_percent",
        "astrbot_watchdog_process_rss_bytes",
        "astrbot_watchdog_process_cpu_percent",
        "astrbot_watchdog_system_uptime_seconds",
    ):
        assert f"# TYPE {name} gauge" in text, name
        assert f"\n{name} " in text, name
    assert "astrbot_watchdog_target_state" in text


def test_system_degrades_when_psutil_missing(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(sysinfo_mod, "psutil", None)
    p = _make_plugin(tmp_path, monkeypatch)
    payload = p._dashboard_payload()
    assert payload["system"]["available"] is False
    assert isinstance(payload["targets"], list)  # 看板主功能不受影响
    text = p._metrics_text()
    assert "astrbot_watchdog_target_state" in text
    assert "astrbot_watchdog_system_cpu_percent" not in text


def test_system_snapshot_without_sampler() -> None:
    class Bare:
        logger = types.SimpleNamespace(warning=lambda *a, **k: None)

    from astrbot_plugin_qq_watchdog.web_mixin import WebMixin

    res = WebMixin._system_snapshot(Bare())  # type: ignore[arg-type]
    assert res == {"available": False, "reason": "未初始化"}


# ----------------------------------------------------------------------
# /wd_sys 服务器状态命令与插件数据目录占用
# ----------------------------------------------------------------------


class _CmdEvent:
    unified_msg_origin = "webchat:FriendMessage:tester"

    def __init__(self, admin: bool = True) -> None:
        self._admin = admin

    def is_admin(self) -> bool:
        return self._admin

    def plain_result(self, text: str) -> str:
        return text


def _run_sys_cmd(plugin: QQWatchdogPlugin, admin: bool = True) -> str:
    import asyncio

    async def collect() -> list[str]:
        return [msg async for msg in plugin.cmd_sys(_CmdEvent(admin))]

    return "\n".join(asyncio.run(collect()))


def test_format_bytes_units() -> None:
    from astrbot_plugin_qq_watchdog.utils import format_bytes

    assert format_bytes(0) == "0 B"
    assert format_bytes(512) == "512 B"
    assert format_bytes(1024) == "1.0 KB"
    assert format_bytes(1536) == "1.5 KB"
    assert format_bytes(int(2.5 * _GB)) == "2.5 GB"
    assert format_bytes(200, per_second=True) == "200 B/s"
    assert format_bytes(None) == "0 B"
    assert format_bytes("bad") == "0 B"


def test_sampler_reports_plugin_data_dir_bytes(tmp_path, monkeypatch) -> None:
    fake = FakePsutil()
    monkeypatch.setattr(sysinfo_mod, "psutil", fake)
    (tmp_path / "exports").mkdir()
    (tmp_path / "state.json").write_bytes(b"x" * 100)
    (tmp_path / "exports" / "backup.json").write_bytes(b"y" * 300)

    sampler = SystemSampler(tmp_path)
    res = sampler.collect()
    assert res["plugin"]["data_path"] == str(tmp_path)
    assert res["plugin"]["data_bytes"] == 400
    assert sampler.data_usage_bytes() == 400

    missing = SystemSampler(tmp_path / "not-exists")
    assert missing.data_usage_bytes() == 0


def test_cmd_sys_outputs_server_and_process_usage(tmp_path, monkeypatch) -> None:
    fake = FakePsutil()
    monkeypatch.setattr(sysinfo_mod, "psutil", fake)
    clock = {"now": 2000.0}
    monkeypatch.setattr(sysinfo_mod.time, "time", lambda: clock["now"])
    monkeypatch.setattr(sysinfo_mod.platform, "system", lambda: "Windows")
    (tmp_path / "state.json").write_bytes(b"x" * 2048)
    p = _make_plugin(tmp_path, monkeypatch)

    text = _run_sys_cmd(p)
    assert "看门狗监控 · 服务器状态" in text
    assert "主机：" in text and "已运行" in text
    assert "CPU：12.5%（4 核）" in text
    assert "内存：8.0 GB / 16.0 GB（50.0%）" in text
    assert "磁盘（数据分区）：100.0 GB / 200.0 GB（50.0%）" in text
    assert "网络：" in text and "累计" in text
    # 进程 CPU 已折算为整机占比（25% / 4 核 = 6.2%），内存占比 256MB / 16GB = 1.6%
    assert (
        "AstrBot 进程：PID 4321 · CPU 6.2%（占整机）"
        "· 内存 256.0 MB（1.6%）· 线程 12" in text
    )
    assert "插件数据目录：2.0 KB" in text
    assert "含本插件" not in text
    assert "说明：" not in text
    # Windows 上不出现负载均值
    assert "负载" not in text

    # 第二次查看：过了 10 秒、累计流量增长 → 网络速率可计算（200 B/s、1000 B/s）
    clock["now"] = 2010.0
    fake.net_sent = 3000
    fake.net_recv = 12000
    text2 = _run_sys_cmd(p)
    assert "↑ 200 B/s / ↓ 1000 B/s" in text2


def test_cmd_sys_requires_admin(tmp_path, monkeypatch) -> None:
    fake = FakePsutil()
    monkeypatch.setattr(sysinfo_mod, "psutil", fake)
    p = _make_plugin(tmp_path, monkeypatch)
    assert _run_sys_cmd(p, admin=False) == "该命令仅管理员可用。"


def test_cmd_sys_unavailable_when_psutil_missing(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(sysinfo_mod, "psutil", None)
    p = _make_plugin(tmp_path, monkeypatch)
    assert _run_sys_cmd(p) == "服务器状态暂不可用：psutil 不可用"
