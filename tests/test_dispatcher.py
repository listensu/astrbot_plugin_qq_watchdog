"""分发器与 Notifier 单元测试（FR-9 / AC3 渠道降级）。

运行：python -m pytest tests/ -q
"""

import asyncio
import sys
from pathlib import Path

# 把插件包的父目录加入 path，以包名方式导入，保证相对导入可用。
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from astrbot_plugin_qq_watchdog.dispatcher import dispatch  # noqa: E402
from astrbot_plugin_qq_watchdog.notifiers.base import BaseNotifier  # noqa: E402


class FakeNotifier(BaseNotifier):
    """可控的假渠道：设置 ok 序列模拟每次发送的成败。"""

    def __init__(self, name: str, ok_sequence: list[bool]) -> None:
        super().__init__(name=name)
        self.ok_sequence = ok_sequence
        self.calls = 0

    async def send(self, title: str, text: str) -> bool:
        idx = min(self.calls, len(self.ok_sequence) - 1)
        self.calls += 1
        return self.ok_sequence[idx]


def test_sequential_fallback_ac3():
    """按序降级：首个渠道失败，第二个成功即停止（AC3）。"""
    a = FakeNotifier("a", [False])
    b = FakeNotifier("b", [True])
    result = asyncio.run(dispatch([a, b], "t", "body", mode="sequential", retries=0))
    assert result.ok is True
    assert result.delivered == ["b"]
    assert a.calls == 1
    assert b.calls == 1


def test_retry_then_success_fr52():
    """单渠道重试：第一次失败、第二次成功后送达（FR-5.2）。"""
    a = FakeNotifier("a", [False, True])
    result = asyncio.run(dispatch([a], "t", "body", mode="sequential", retries=2))
    assert result.ok is True
    assert a.calls == 2


def test_all_failed_fr53():
    """全部渠道失败时 delivered 为空，由调用方落盘（FR-5.3）。"""
    a = FakeNotifier("a", [False])
    b = FakeNotifier("b", [False])
    result = asyncio.run(dispatch([a, b], "t", "body", retries=1))
    assert result.ok is False
    assert result.delivered == []
    assert set(result.failed) == {"a", "b"}


def test_parallel_broadcast_fr51():
    """并行广播：所有渠道都尝试，成功的都记录（FR-5.1）。"""
    a = FakeNotifier("a", [True])
    b = FakeNotifier("b", [False])
    c = FakeNotifier("c", [True])
    result = asyncio.run(dispatch([a, b, c], "t", "body", mode="parallel", retries=0))
    assert set(result.delivered) == {"a", "c"}
    assert "b" in result.failed


def test_dedup_fr54():
    """同名渠道去重，只尝试一次（FR-5.4）。"""
    a = FakeNotifier("a", [True])
    a2 = FakeNotifier("a", [True])
    result = asyncio.run(dispatch([a, a2], "t", "body", retries=0))
    assert result.delivered == ["a"]
    assert a.calls == 1
    assert a2.calls == 0


def test_exception_does_not_crash_fr81():
    """渠道抛异常不外泄，分发器继续降级（FR-8.1）。"""

    class Boom(BaseNotifier):
        def __init__(self):
            super().__init__(name="boom")

        async def send(self, title, text):
            raise RuntimeError("boom")

    good = FakeNotifier("good", [True])
    result = asyncio.run(dispatch([Boom(), good], "t", "body", retries=0))
    assert result.delivered == ["good"]
