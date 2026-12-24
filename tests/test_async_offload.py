"""后台任务卸载测试：定时推送不阻塞探活主循环，终止时清理后台任务。"""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from astrbot.api.star import StarTools  # noqa: E402
from astrbot_plugin_qq_watchdog.main import QQWatchdogPlugin  # noqa: E402
from astrbot_plugin_qq_watchdog.probe import ProbeResult  # noqa: E402


class FakeContext:
    def __init__(self) -> None:
        self.platform_manager = type("PM", (), {"platform_insts": []})()
        self.registered_web_apis: list = []

    async def get_locale(self, umo=None) -> str:  # noqa: ARG002
        return "zh-CN"

    def get_platform_inst(self, platform_id):  # noqa: ARG002
        return None

    def register_web_api(self, route, handler, methods, desc) -> None:
        self.registered_web_apis.append((route, handler, methods, desc))


class FakeConfig(dict):
    def save_config(self) -> None:
        self["_saved"] = True


class FakeProbe:
    def __init__(self, ok: bool = True) -> None:
        self.platform_id = ""
        self.ok = ok

    async def probe(self) -> ProbeResult:
        return ProbeResult(ok=self.ok, method="instance", reason="")


def make_plugin(tmp_path, monkeypatch, cfg: dict | None = None) -> QQWatchdogPlugin:
    monkeypatch.setattr(
        StarTools, "get_data_dir", classmethod(lambda cls, n=None: tmp_path)
    )
    return QQWatchdogPlugin(FakeContext(), config=FakeConfig(cfg or {}))


def test_probe_cycle_offloads_scheduled_reports(tmp_path, monkeypatch) -> None:
    """定时推送在后台任务中执行：探活轮次立即返回，且后台任务单飞。"""
    p = make_plugin(tmp_path, monkeypatch)
    p.probe = FakeProbe(ok=True)
    calls: list[int] = []

    async def slow_reports() -> None:
        calls.append(1)
        await asyncio.sleep(0.15)

    monkeypatch.setattr(p, "_maybe_scheduled_reports", slow_reports)

    async def run() -> float:
        started = time.monotonic()
        await p._run_probe_cycle()
        elapsed = time.monotonic() - started
        task = p._reports_task
        assert task is not None
        assert not task.done()
        # 再次触发不会重复创建后台任务（单飞）
        p._spawn_scheduled_reports()
        assert p._reports_task is task
        await task
        return elapsed

    elapsed = asyncio.run(run())
    assert elapsed < 0.1
    assert calls == [1]
    assert p._reports_task is not None and p._reports_task.done()


def test_spawn_scheduled_reports_skips_when_running(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    started = 0
    release = asyncio.Event()

    async def slow_reports() -> None:
        nonlocal started
        started += 1
        await release.wait()

    monkeypatch.setattr(p, "_maybe_scheduled_reports", slow_reports)

    async def run() -> None:
        p._spawn_scheduled_reports()
        first = p._reports_task
        assert first is not None
        await asyncio.sleep(0)
        assert started == 1
        p._spawn_scheduled_reports()
        assert p._reports_task is first
        assert started == 1
        release.set()
        await first
        # 任务结束后允许再次调度
        p._spawn_scheduled_reports()
        assert p._reports_task is not first
        await p._reports_task

    asyncio.run(run())
    assert started == 2


def test_run_scheduled_reports_logs_errors_and_flushes(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    flushes: list[int] = []

    async def boom() -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(p, "_maybe_scheduled_reports", boom)
    monkeypatch.setattr(p.store, "flush", lambda: flushes.append(1))
    asyncio.run(p._run_scheduled_reports())
    assert flushes == [1]


def test_terminate_cancels_reports_task(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    cancelled: list[int] = []

    async def forever() -> None:
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            cancelled.append(1)
            raise

    async def run() -> None:
        p._reports_task = asyncio.create_task(forever())
        await asyncio.sleep(0)
        await p.terminate()
        assert p._reports_task is None
        assert cancelled == [1]

    asyncio.run(run())
