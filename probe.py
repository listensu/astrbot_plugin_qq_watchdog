"""在线状态探活封装（FR-1）。

三种判定方式按可用性降级（FR-1.2）：
    1. 平台实例连接态：context.get_platform_inst(platform_id).get_client() 取 OneBot
       客户端，调用 get_status；内部接口不稳定，全部隔离在本模块（§6.3）。
    2. 主动 API 探活：协议端 HTTP GET /get_status，超时/异常视为失败。
    3. 心跳兜底：最近一次收到被监控端消息的时间，超过 heartbeat_timeout 视为可疑。

本模块不直接 import astrbot，而是通过注入的 context 调用，降低耦合、便于测试。
网络 I/O 全部为 async，并用 asyncio.wait_for 设置超时上限（FR-8.2）。
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass
from typing import Any

import httpx

DEFAULT_TIMEOUT = 5.0


@dataclass
class ProbeResult:
    """单次探活结果。"""

    ok: bool
    method: str  # instance / http / heartbeat / none
    reason: str = ""
    detail: dict[str, Any] | None = None


class PlatformProbe:
    """对被监控端执行探活。

    Args:
        context: AstrBot Context（提供 get_platform_inst）。
        platform_id: 被监控平台实例 ID，如 'aiocqhttp'。
        http_status_url: 协议端 HTTP /get_status 完整 URL；为空则跳过方式 2。
        heartbeat_timeout: 心跳超时秒数；>0 启用方式 3。
        timeout: 单次网络调用超时上限秒数。
    """

    def __init__(
        self,
        context: Any,
        platform_id: str = "aiocqhttp",
        http_status_url: str = "",
        heartbeat_timeout: int = 120,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        self.context = context
        self.platform_id = platform_id
        self.http_status_url = (http_status_url or "").strip()
        self.heartbeat_timeout = max(0, int(heartbeat_timeout))
        self.timeout = max(0.1, float(timeout))
        self.last_message_ts = 0.0

    def note_message(self) -> None:
        """由消息事件处理器调用，记录被监控端最近活跃时间（心跳兜底）。"""
        self.last_message_ts = time.time()

    async def probe(self) -> ProbeResult:
        """按优先级依次尝试三种判定方式，返回首个成功结果。

        所有方式都失败时返回 ok=False，reason 汇总最后的错误。
        """
        last_reason = "no probe method available"

        # 方式 1：平台实例连接态（内部接口，隔离在此）。
        try:
            result = await asyncio.wait_for(
                self._probe_instance(), timeout=self.timeout
            )
            if result.ok:
                return result
            last_reason = result.reason
        except asyncio.TimeoutError:
            last_reason = f"instance probe timed out ({self.timeout}s)"
        except Exception as exc:  # noqa: BLE001 - 内部接口不稳定，任何异常都降级
            last_reason = f"instance probe error: {type(exc).__name__}: {exc}"

        # 方式 2：协议端 HTTP /get_status。
        if self.http_status_url:
            try:
                result = await asyncio.wait_for(
                    self._probe_http(), timeout=self.timeout
                )
                if result.ok:
                    return result
                last_reason = result.reason
            except asyncio.TimeoutError:
                last_reason = f"http probe timed out ({self.timeout}s)"
            except Exception as exc:  # noqa: BLE001
                last_reason = f"http probe error: {type(exc).__name__}: {exc}"

        # 方式 3：心跳兜底。仅在前两种无法确认在线时使用，避免"安静但在线"误判：
        # 它只能把"未知"变成"可疑在线"，不能推翻前两种明确判定的下线。
        if self.heartbeat_timeout > 0 and self.last_message_ts > 0:
            age = time.time() - self.last_message_ts
            if age <= self.heartbeat_timeout:
                return ProbeResult(
                    ok=True,
                    method="heartbeat",
                    reason=f"last message {age:.0f}s ago (within heartbeat window)",
                )
            last_reason = (
                f"heartbeat stale: last message {age:.0f}s ago "
                f"(> {self.heartbeat_timeout}s)"
            )

        return ProbeResult(ok=False, method="none", reason=last_reason)

    async def _probe_instance(self) -> ProbeResult:
        """方式 1：通过平台实例客户端调用 get_status。"""
        platform = self.context.get_platform_inst(self.platform_id)
        if platform is None:
            return ProbeResult(
                ok=False,
                method="instance",
                reason=f"platform instance '{self.platform_id}' not found",
            )

        get_client = getattr(platform, "get_client", None)
        if not callable(get_client):
            return ProbeResult(
                ok=False,
                method="instance",
                reason="platform has no get_client()",
            )
        client = get_client()
        call_action = getattr(client, "call_action", None)
        if not callable(call_action):
            return ProbeResult(
                ok=False,
                method="instance",
                reason="client has no call_action()",
            )

        # OneBot v11 get_status 返回 {"good": bool, "online": bool, ...}
        ret = await call_action("get_status")
        if not isinstance(ret, dict):
            return ProbeResult(
                ok=False,
                method="instance",
                reason=f"get_status returned non-dict: {type(ret).__name__}",
                detail={"raw": str(ret)[:200]},
            )
        good = bool(ret.get("good", False))
        online = bool(ret.get("online", True))  # 老版本无 online 字段时以 good 为准
        ok = good and online
        return ProbeResult(
            ok=ok,
            method="instance",
            reason="" if ok else f"get_status reports offline: {ret!r}"[:300],
            detail={"good": good, "online": online},
        )

    async def _probe_http(self) -> ProbeResult:
        """方式 2：HTTP GET /get_status（OneBot v11 协议端）。"""
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.get(self.http_status_url)
        if resp.status_code != 200:
            return ProbeResult(
                ok=False,
                method="http",
                reason=f"/get_status HTTP {resp.status_code}",
            )
        try:
            data = resp.json()
        except ValueError as exc:
            return ProbeResult(
                ok=False,
                method="http",
                reason=f"/get_status invalid JSON: {exc}",
            )
        if not isinstance(data, dict):
            return ProbeResult(
                ok=False,
                method="http",
                reason=f"/get_status returned non-dict: {type(data).__name__}",
            )
        # 协议端可能把结果包在 {"status":"ok","data":{...}} 中。
        payload = data.get("data") if isinstance(data.get("data"), dict) else data
        good = bool(payload.get("good", False))
        online = bool(payload.get("online", True))
        ok = good and online
        return ProbeResult(
            ok=ok,
            method="http",
            reason="" if ok else f"/get_status reports offline: {payload!r}"[:300],
            detail={"good": good, "online": online},
        )
