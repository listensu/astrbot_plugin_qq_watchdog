"""事件级检测：关注群是否把机器人移出、机器人在群内是否被禁言。

通过 OneBot HTTP API（与 ``http_status_url`` 同基础地址）查询：
    * ``get_group_list``           —— 关注群若从列表中消失，判定被移出/群解散
    * ``get_login_info``           —— 取机器人自身 QQ 号
    * ``get_group_member_info``    —— 读取 ``shutdown_time``（部分协议端实现才返回）判断禁言

本模块不依赖 AstrBot；网络访问通过可注入的 ``fetch(action, params)`` 完成，
便于单元测试。每类事件只在进入异常时发一次，恢复正常后发一次恢复事件。
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Awaitable, Callable

import httpx

from .probe import _auth_headers

FetchFn = Callable[[str, dict[str, Any] | None], Awaitable[Any]]


class GroupEventWatcher:
    """群事件巡检器。"""

    def __init__(
        self,
        base_url: str,
        watch_groups: list[str],
        *,
        timeout: float = 5.0,
        fetch: FetchFn | None = None,
        check_mute: bool = True,
        token: str = "",
    ) -> None:
        self.base_url = (base_url or "").strip()
        self.watch_groups = [str(g).strip() for g in watch_groups if str(g).strip()]
        self.timeout = max(0.1, float(timeout))
        self.token = str(token or "").strip()
        self.fetch: FetchFn = fetch or self._default_fetch
        self.check_mute = bool(check_mute)
        # None 表示尚未建立基线（首次巡检只记录，不告警）
        self.known_groups: set[str] | None = None
        # 已发出事件的群：group_id -> group_gone / muted
        self.alerted: dict[str, str] = {}

    def _api_url(self, action: str) -> str:
        url = self.base_url
        if url.endswith("/get_status"):
            url = url[: -len("/get_status")]
        return url.rstrip("/") + "/" + action

    async def _default_fetch(self, action: str, params: dict[str, Any] | None) -> Any:
        headers = _auth_headers(self.token)
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            if headers:
                resp = await client.get(
                    self._api_url(action), params=params or None, headers=headers
                )
            else:
                resp = await client.get(self._api_url(action), params=params or None)
        if resp.status_code != 200:
            if resp.status_code in (401, 403):
                raise RuntimeError(
                    f"{action} HTTP {resp.status_code}（Token 校验失败，请核对 http_token）"
                )
            raise RuntimeError(f"{action} HTTP {resp.status_code}")
        data = resp.json()
        if isinstance(data, dict):
            status = str(data.get("status", "ok") or "ok").lower()
            retcode = data.get("retcode")
            if status not in ("ok", "async") and retcode not in (0, None):
                raise RuntimeError(f"{action} retcode={retcode}")
            if isinstance(data.get("data"), (list, dict)):
                return data["data"]
        return data

    async def _call(self, action: str, params: dict[str, Any] | None = None) -> Any:
        return await asyncio.wait_for(self.fetch(action, params), timeout=self.timeout)

    async def check(self, now: float | None = None) -> list[dict[str, Any]]:
        """执行一次巡检，返回本次新产生的事件（无事件返回空列表）。"""
        now = time.time() if now is None else now
        try:
            groups = await self._call("get_group_list")
        except Exception:  # noqa: BLE001 - 协议端不可用/未实现该接口时静默跳过
            return []
        if not isinstance(groups, list):
            return []
        ids: set[str] = {
            str(g.get("group_id"))
            for g in groups
            if isinstance(g, dict) and g.get("group_id") is not None
        }
        events: list[dict[str, Any]] = []
        if self.known_groups is None:
            # 首次巡检建立基线，避免刚启动就误报。
            self.known_groups = ids
        else:
            for gid in self.watch_groups:
                if (
                    gid in self.known_groups
                    and gid not in ids
                    and gid not in self.alerted
                ):
                    self.alerted[gid] = "group_gone"
                    events.append({"kind": "group_gone", "group": gid})
            for gid in self.watch_groups:
                if gid in ids and self.alerted.get(gid) == "group_gone":
                    self.alerted.pop(gid, None)
                    events.append({"kind": "group_back", "group": gid})
            self.known_groups = ids
        if self.check_mute:
            events.extend(await self._check_mute(ids, now))
        return events

    async def _check_mute(self, ids: set[str], now: float) -> list[dict[str, Any]]:
        """读取机器人在关注群的禁言状态（字段缺失则视为未禁言）。"""
        try:
            login = await self._call("get_login_info")
        except Exception:  # noqa: BLE001
            return []
        uid = login.get("user_id") if isinstance(login, dict) else None
        if not uid:
            return []
        events: list[dict[str, Any]] = []
        for gid in self.watch_groups:
            if gid not in ids:
                continue
            try:
                info = await self._call(
                    "get_group_member_info",
                    {"group_id": gid, "user_id": uid, "no_cache": True},
                )
            except Exception:  # noqa: BLE001 - 协议端未实现该接口则跳过
                continue
            shutdown = 0
            if isinstance(info, dict):
                try:
                    shutdown = int(info.get("shutdown_time", 0) or 0)
                except (TypeError, ValueError):
                    shutdown = 0
            muted = shutdown > now
            key = f"{gid}:mute"
            if muted and key not in self.alerted:
                self.alerted[key] = "muted"
                events.append({"kind": "muted", "group": gid, "until": shutdown})
            elif not muted and key in self.alerted:
                self.alerted.pop(key, None)
                events.append({"kind": "unmuted", "group": gid})
        return events
