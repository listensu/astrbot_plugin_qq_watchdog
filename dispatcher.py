"""告警分发器（FR-5）。

职责：
    * 按优先级顺序降级或并行广播（FR-5.1）。
    * 单渠道失败重试 channel_retries 次（FR-5.2）。
    * 同一事件去重：一次 dispatch 内每个渠道最多送达一次（FR-5.4）。
    * 全部失败时返回空的成功列表，由调用方落盘"未送达告警"（FR-5.3）。

分发器不关心渠道具体实现，只依赖 BaseNotifier.send，便于单元测试。
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass

from astrbot.api import logger

from .notifiers.base import BaseNotifier


@dataclass
class DispatchResult:
    """分发结果。"""

    delivered: list[str]  # 送达成功的渠道 name
    failed: list[str]  # 尝试过但失败的渠道 name

    @property
    def ok(self) -> bool:
        return bool(self.delivered)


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
) -> DispatchResult:
    """把一条告警分发给渠道列表。

    Args:
        notifiers: 已按优先级排序的渠道列表。
        title: 标题。
        text: 正文。
        mode: 'sequential' 按序降级（首个成功即停）或 'parallel' 并行广播。
        retries: 单渠道失败重试次数。

    Returns:
        DispatchResult，含送达/失败渠道名。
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
        return DispatchResult(delivered=[], failed=[])

    if mode == "parallel":
        results = await asyncio.gather(
            *(_send_with_retry(n, title, text, retries) for n in unique),
            return_exceptions=True,
        )
        delivered = [
            n.name
            for n, r in zip(unique, results)
            if r is True  # type: ignore[comparison-overlap]
        ]
        failed = [n.name for n, r in zip(unique, results) if r is not True]  # type: ignore[comparison-overlap]
        return DispatchResult(delivered=delivered, failed=failed)

    # 默认按序降级。
    delivered: list[str] = []
    failed: list[str] = []
    for n in unique:
        if await _send_with_retry(n, title, text, retries):
            delivered.append(n.name)
            break  # 按序降级：首个成功即停止
        failed.append(n.name)
    return DispatchResult(delivered=delivered, failed=failed)
