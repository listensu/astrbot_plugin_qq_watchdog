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
        check_login_info: 为 True 时，在基础探活成功后追加 OneBot get_login_info 复核登录态。
        watch_groups: 需要检测消息活跃度的群号列表。
        group_idle_timeout: 群超过该秒数无新消息则判失败（<=0 关闭群活跃度检测）。
        group_last_msg: 群最近消息时间字典（由调用方共享，便于消息事件更新）。
    """

    def __init__(
        self,
        context: Any,
        platform_id: str = "aiocqhttp",
        http_status_url: str = "",
        heartbeat_timeout: int = 120,
        timeout: float = DEFAULT_TIMEOUT,
        check_login_info: bool = False,
        watch_groups: list[str] | None = None,
        group_idle_timeout: float = 0.0,
        group_last_msg: dict[str, float] | None = None,
    ) -> None:
        self.context = context
        self.platform_id = platform_id
        self.http_status_url = (http_status_url or "").strip()
        self.heartbeat_timeout = max(0, int(heartbeat_timeout))
        self.timeout = max(0.1, float(timeout))
        self.check_login_info = bool(check_login_info)
        self.watch_groups = [
            str(g).strip() for g in (watch_groups or []) if str(g).strip()
        ]
        self.group_idle_timeout = max(0.0, float(group_idle_timeout or 0.0))
        self.group_last_msg = group_last_msg if group_last_msg is not None else {}
        self.last_message_ts = 0.0

    def note_message(self) -> None:
        """由消息事件处理器调用，记录被监控端最近活跃时间（心跳兜底）。"""
        self.last_message_ts = time.time()

    def note_group_message(self, group_id: str, ts: float | None = None) -> None:
        """记录被监控群最近一条消息时间（群活跃度检测用）。"""
        gid = str(group_id or "").strip()
        if gid:
            self.group_last_msg[gid] = time.time() if ts is None else float(ts)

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
                return await self._apply_extra_checks(result)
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
                    return await self._apply_extra_checks(result)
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
                return await self._apply_extra_checks(
                    ProbeResult(
                        ok=True,
                        method="heartbeat",
                        reason=f"last message {age:.0f}s ago (within heartbeat window)",
                    )
                )
            last_reason = (
                f"heartbeat stale: last message {age:.0f}s ago "
                f"(> {self.heartbeat_timeout}s)"
            )

        return ProbeResult(ok=False, method="none", reason=last_reason)

    # ------------------------------------------------------------------
    # 附加检查：账号登录态 / 群消息活跃度
    # ------------------------------------------------------------------
    def _action_url(self, action: str) -> str:
        """按 http_status_url 推导同基础地址的 OneBot HTTP API 地址。"""
        url = self.http_status_url
        if not url:
            return ""
        if url.endswith("/get_status"):
            return url[: -len("/get_status")] + "/" + action
        return url.rstrip("/") + "/" + action

    async def _fetch_json(self, url: str) -> dict:
        """GET 一个 OneBot HTTP API 并返回 JSON 字典（独立方法便于单测打桩）。"""
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.get(url)
        if resp.status_code != 200:
            raise RuntimeError(f"HTTP {resp.status_code}")
        data = resp.json()
        if not isinstance(data, dict):
            raise ValueError(f"expected JSON object, got {type(data).__name__}")
        return data

    async def _check_login_info(self) -> ProbeResult:
        """调用 OneBot get_login_info，确认仍有登录账号（未掉线/被挤下线）。"""
        data = await self._fetch_json(self._action_url("get_login_info"))
        payload = data.get("data") if isinstance(data.get("data"), dict) else data
        uid = payload.get("user_id") if isinstance(payload, dict) else None
        status = str(data.get("status", "ok") or "ok").lower()
        retcode = data.get("retcode")
        if status not in ("ok", "async") and retcode not in (0, None):
            return ProbeResult(
                ok=False,
                method="login",
                reason=f"get_login_info retcode={retcode}",
            )
        if not uid:
            return ProbeResult(
                ok=False,
                method="login",
                reason="get_login_info: no logged-in user_id",
            )
        return ProbeResult(
            ok=True,
            method="login",
            detail={"user_id": uid, "nickname": payload.get("nickname", "")},
        )

    def _check_groups(self) -> ProbeResult | None:
        """检查关注群的消息活跃度；无异常返回 None。"""
        now = time.time()
        for gid in self.watch_groups:
            last = float(self.group_last_msg.get(gid, 0.0) or 0.0)
            if last <= 0:
                # 首次观察：记录基线，从此刻开始计时，避免刚启动就误报。
                self.group_last_msg[gid] = now
                continue
            idle = now - last
            if idle > self.group_idle_timeout:
                return ProbeResult(
                    ok=False,
                    method="group",
                    reason=(
                        f"group {gid} idle for {idle:.0f}s "
                        f"(> {self.group_idle_timeout:.0f}s)"
                    ),
                )
        return None

    async def _apply_extra_checks(self, result: ProbeResult) -> ProbeResult:
        """基础探活成功后，追加账号登录态 / 群活跃度检查。"""
        if not result.ok:
            return result
        if self.check_login_info and self.http_status_url:
            try:
                check = await asyncio.wait_for(
                    self._check_login_info(), timeout=self.timeout
                )
            except asyncio.TimeoutError:
                return ProbeResult(
                    ok=False,
                    method="login",
                    reason=f"get_login_info timed out ({self.timeout}s)",
                )
            except Exception as exc:  # noqa: BLE001
                return ProbeResult(
                    ok=False,
                    method="login",
                    reason=f"get_login_info error: {type(exc).__name__}: {exc}",
                )
            if not check.ok:
                return ProbeResult(ok=False, method="login", reason=check.reason)
        if self.watch_groups and self.group_idle_timeout > 0:
            group_fail = self._check_groups()
            if group_fail is not None:
                return group_fail
        return result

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
