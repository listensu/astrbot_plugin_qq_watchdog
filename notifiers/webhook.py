"""B 类渠道：通用 Webhook（httpx POST JSON，P2）。

预留给外部告警系统（钉钉/飞书自定义机器人、企业微信机器人、自建服务）。
secret 只作为可选请求头，不写日志（§11）。
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
from astrbot.api import logger

from .base import BaseNotifier


class WebhookNotifier(BaseNotifier):
    """向指定 URL POST 一段 JSON 告警。

    payload 形如 {"title": ..., "text": ...}，兼容大多数自定义机器人；
    如目标需要特定结构，可在集成测试中调整。
    """

    def __init__(
        self,
        url: str,
        secret: str = "",
        timeout: float = 10.0,
    ) -> None:
        super().__init__(name="webhook")
        self.url = (url or "").strip()
        self.secret = secret  # 不写日志
        self.timeout = max(0.1, float(timeout))

    async def send(self, title: str, text: str) -> bool:
        if not self.url:
            logger.warning("[webhook] URL 为空，跳过")
            return False
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if self.secret:
            headers["Authorization"] = f"Bearer {self.secret}"
        payload: dict[str, Any] = {"title": title, "text": text}
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await asyncio.wait_for(
                    client.post(self.url, json=payload, headers=headers),
                    timeout=self.timeout,
                )
            ok = 200 <= resp.status_code < 300
            if not ok:
                logger.warning("[webhook] 返回 HTTP %d", resp.status_code)
            return ok
        except asyncio.TimeoutError:
            logger.warning("[webhook] 发送超时（%.1fs）", self.timeout)
            return False
        except Exception as exc:  # noqa: BLE001
            logger.error("[webhook] 发送失败: %s: %s", type(exc).__name__, exc)
            return False
