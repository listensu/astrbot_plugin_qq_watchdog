"""告警分发器（FR-5）。

职责：
    * 按优先级顺序降级或并行广播（FR-5.1）。
    * 单渠道失败重试 channel_retries 次（FR-5.2）。
    * 同一事件去重：一次 dispatch 内每个渠道最多送达一次（FR-5.4）。
    * 全部失败时返回空的成功列表，由调用方落盘"未送达告警"（FR-5.3）。
    * 可选渠道熔断（ChannelBreaker）：单渠道连续失败达阈值后临时跳过。

分发器不关心渠道具体实现，只依赖 BaseNotifier.send，便于单元测试。
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from astrbot.api import logger

from .notifiers.base import BaseNotifier


@dataclass
class DispatchResult:
    """分发结果。"""

    delivered: list[str]  # 送达成功的渠道 name
    failed: list[str]  # 尝试过但失败的渠道 name
    skipped: list[str] = field(default_factory=list)  # 熔断跳过、未尝试的渠道 name

    @property
    def ok(self) -> bool:
        return bool(self.delivered)


class ChannelBreaker:
    """渠道熔断器（内存态）：单渠道连续失败达阈值后临时跳过。

    * ``threshold <= 0`` 或 ``cooldown <= 0`` 时禁用（永不跳过）。
    * 连续失败达到 threshold 次 → 打开熔断 ``cooldown`` 秒；
    * 冷却到期后放行一次试探：成功则清零，失败则再次熔断。
    """

    def __init__(
        self,
        threshold: int = 3,
        cooldown: int = 300,
        now_fn: Callable[[], float] | None = None,
    ) -> None:
        self.threshold = max(0, int(threshold))
        self.cooldown = max(0, int(cooldown))
        self._now = now_fn or time.time
        self._state: dict[str, dict[str, float]] = {}

    def enabled(self) -> bool:
        return self.threshold > 0 and self.cooldown > 0

    def should_skip(self, name: str) -> bool:
        """该渠道当前是否处于熔断期（应跳过）。"""
        if not self.enabled():
            return False
        st = self._state.get(name)
        return bool(st and float(st.get("open_until", 0.0)) > float(self._now()))

    def record_success(self, name: str) -> None:
        self._state.pop(name, None)

    def record_failure(self, name: str) -> None:
        if not self.enabled():
            return
        st = self._state.setdefault(name, {"failures": 0.0, "open_until": 0.0})
        st["failures"] = float(st.get("failures", 0.0)) + 1.0
        if st["failures"] >= self.threshold:
            st["open_until"] = float(self._now()) + self.cooldown

    def snapshot(self) -> dict[str, Any]:
        """返回当前熔断状态副本（供测试/诊断）。"""
        return {name: dict(st) for name, st in self._state.items()}


async def _send_with_retry(
    notifier: BaseNotifier,
    title: str,
    text: str,
    retries: int,
) -> bool:
    """对单个渠道执行最多 1+retries 次尝试，任一成功即返回 True。"""
    attempts = max(0, int(retries)) + 1
    for i in range(attempts):
        try:
            if await notifier.send(title, text):
                return True
        except Exception as exc:  # noqa: BLE001 - 兜底，渠道本应自行捕获
            logger.error(
                "[dispatch] %s 第 %d 次异常: %s: %s",
                notifier.name,
                i + 1,
                type(exc).__name__,
                exc,
            )
        if i + 1 < attempts:
            # 重试之间短暂退避，避免瞬时故障下立即重试。
            await asyncio.sleep(min(0.5 * (i + 1), 2.0))
    return False


async def dispatch(
    notifiers: list[BaseNotifier],
    title: str,
    text: str,
    *,
    mode: str = "sequential",
    retries: int = 2,
    breaker: ChannelBreaker | None = None,
) -> DispatchResult:
    """把一条告警分发给渠道列表。

    Args:
        notifiers: 已按优先级排序的渠道列表。
        title: 标题。
        text: 正文。
        mode: 'sequential' 按序降级（首个成功即停）或 'parallel' 并行广播。
        retries: 单渠道失败重试次数。
        breaker: 可选的渠道熔断器；熔断中的渠道直接跳过（记入 skipped）。

    Returns:
        DispatchResult，含送达/失败/熔断跳过的渠道名。
    """
    # 去重（FR-5.4）：同名渠道只保留第一个。
    seen: set[str] = set()
    unique: list[BaseNotifier] = []
    for n in notifiers:
        if n.name in seen:
            continue
        seen.add(n.name)
        unique.append(n)

    if not unique:
        return DispatchResult(delivered=[], failed=[], skipped=[])

    async def _try(n: BaseNotifier) -> bool:
        ok = await _send_with_retry(n, title, text, retries)
        if breaker is not None:
            if ok:
                breaker.record_success(n.name)
            else:
                breaker.record_failure(n.name)
        return ok

    if mode == "parallel":
        active: list[BaseNotifier] = []
        skipped: list[str] = []
        for n in unique:
            if breaker is not None and breaker.should_skip(n.name):
                logger.warning("[dispatch] 渠道 %s 处于熔断期，跳过", n.name)
                skipped.append(n.name)
            else:
                active.append(n)
        results = await asyncio.gather(
            *(_try(n) for n in active),
            return_exceptions=True,
        )
        delivered = [
            n.name
            for n, r in zip(active, results)
            if r is True  # type: ignore[comparison-overlap]
        ]
        failed = [n.name for n, r in zip(active, results) if r is not True]  # type: ignore[comparison-overlap]
        return DispatchResult(delivered=delivered, failed=failed, skipped=skipped)

    # 默认按序降级。
    delivered = []
    failed = []
    skipped = []
    for n in unique:
        if breaker is not None and breaker.should_skip(n.name):
            logger.warning("[dispatch] 渠道 %s 处于熔断期，跳过", n.name)
            skipped.append(n.name)
            continue
        if await _try(n):
            delivered.append(n.name)
            break  # 按序降级：首个成功即停止
        failed.append(n.name)
    return DispatchResult(delivered=delivered, failed=failed, skipped=skipped)
