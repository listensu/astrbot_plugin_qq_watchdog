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
import re
import time
from dataclasses import dataclass
from typing import Any

import httpx

from .platform_health import SUPPORTED_ADAPTERS
from .platform_health import adapter_type_of
from .platform_health import check_adapter_health

DEFAULT_TIMEOUT = 3.0


def _auth_headers(token: str = "") -> dict[str, str]:
    """把 http_token 配置转为 OneBot HTTP 鉴权头；留空返回空字典。

    兼容用户直接粘贴带 ``Bearer`` 前缀的 Token，避免出现双重前缀。
    """
    raw = str(token or "").strip()
    if raw.lower().startswith("bearer "):
        raw = raw[7:].strip()
    return {"Authorization": f"Bearer {raw}"} if raw else {}


@dataclass
class ProbeResult:
    """单次探活结果。"""

    ok: bool
    method: str  # instance / http / heartbeat / none
    reason: str = ""
    detail: dict[str, Any] | None = None


@dataclass
class ConnectivityResult:
    """本机外网连通性判定结果（断网归因用）。"""

    reachable: bool | None
    endpoint: str = ""
    reason: str = ""
    latency_ms: float = 0.0


def _parse_endpoints(urls: Any) -> list[str]:
    """把配置中的探测地址（字符串或列表）解析为去重后的 URL 列表。"""
    if isinstance(urls, str):
        raw_items = re.split(r"[,，;；\n]+", urls)
    elif isinstance(urls, (list, tuple)):
        raw_items = [str(item) for item in urls]
    else:
        raw_items = []
    result: list[str] = []
    for item in raw_items:
        url = item.strip()
        if url and url not in result:
            result.append(url)
    return result


async def check_external_connectivity(
    urls: Any, timeout: float = 3.0
) -> ConnectivityResult:
    """依次探测外网地址：任一地址返回 HTTP <500 即判定本机外网可达。

    仅用于掉线归因（QQ 适配器异常 vs 本机断网），全部失败时 reachable=False，
    未配置地址返回 reachable=None。
    """
    endpoints = _parse_endpoints(urls)
    if not endpoints:
        return ConnectivityResult(reachable=None, reason="未配置外网探测地址")
    timeout = max(0.2, float(timeout or 3.0))
    last_reason = ""
    for url in endpoints:
        started = time.monotonic()
        try:
            async with httpx.AsyncClient(
                timeout=timeout, follow_redirects=False
            ) as client:
                resp = await asyncio.wait_for(client.get(url), timeout=timeout)
            elapsed = (time.monotonic() - started) * 1000.0
            # 能收到 HTTP 响应（含 3xx/4xx）说明本机到外网链路可达。
            if int(resp.status_code) < 500:
                return ConnectivityResult(
                    reachable=True,
                    endpoint=url,
                    reason=f"HTTP {resp.status_code}",
                    latency_ms=round(elapsed, 1),
                )
            last_reason = f"{url} HTTP {resp.status_code}"
        except asyncio.TimeoutError:
            last_reason = f"{url} 超时（{timeout:g}s）"
        except Exception as exc:  # noqa: BLE001 - 探测异常视为该地址不可达
            last_reason = f"{url} {type(exc).__name__}"
    return ConnectivityResult(
        reachable=False, reason=last_reason or "全部探测地址不可达"
    )


DEFAULT_ONEBOT_HTTP_PORTS: tuple[int, ...] = (3000, 3001, 5700, 6700)
# 自动检测的候选主机：先本机回环，再尝试容器部署常见服务名 / Docker 宿主机别名。
DEFAULT_DETECT_HOSTS: tuple[str, ...] = (
    "127.0.0.1",
    "napcat",
    "host.docker.internal",
)


def _parse_ports(raw: Any) -> list[int]:
    """把候选端口配置（None / 字符串 / 列表）解析为去重端口列表。"""
    if raw is None:
        return list(DEFAULT_ONEBOT_HTTP_PORTS)
    if isinstance(raw, str):
        items = re.split(r"[,，;；\s]+", raw)
    elif isinstance(raw, (list, tuple, set)):
        items = [str(item) for item in raw]
    else:
        items = []
    ports: list[int] = []
    for item in items:
        try:
            port = int(str(item).strip())
        except (TypeError, ValueError):
            continue
        if 1 <= port <= 65535 and port not in ports:
            ports.append(port)
    return ports or list(DEFAULT_ONEBOT_HTTP_PORTS)


def _parse_hosts(host: str | None = None, hosts: Any = None) -> list[str]:
    """解析自动检测候选主机：显式 host 优先，其次 hosts，最后默认候选列表。"""
    if host is not None and str(host).strip():
        raw_items: list[str] = [str(host)]
    elif hosts is not None:
        if isinstance(hosts, str):
            raw_items = re.split(r"[,，;；\s]+", hosts)
        elif isinstance(hosts, (list, tuple, set)):
            raw_items = [str(item) for item in hosts]
        else:
            raw_items = []
    else:
        raw_items = list(DEFAULT_DETECT_HOSTS)
    cleaned: list[str] = []
    for item in raw_items:
        text = str(item).strip()
        # 容忍误填成 URL 或带路径的值，只保留主机部分。
        text = re.sub(r"^https?://", "", text, flags=re.IGNORECASE)
        text = text.split("/", 1)[0].strip()
        if text and text not in cleaned:
            cleaned.append(text)
    return cleaned or ["127.0.0.1"]


async def _probe_onebot_http(
    host: str, port: int, url: str, timeout: float, token: str = ""
) -> dict[str, Any]:
    """探测单个候选地址的 ``/get_status`` 是否为 OneBot HTTP API。"""
    started = time.monotonic()
    entry: dict[str, Any] = {
        "host": host,
        "port": port,
        "url": url,
        "ok": False,
        "online": False,
        "status": "unreachable",
        "reason": "",
        "latency_ms": 0.0,
    }
    headers = _auth_headers(token)
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            if headers:
                resp = await asyncio.wait_for(
                    client.get(url, headers=headers), timeout=timeout
                )
            else:
                resp = await asyncio.wait_for(client.get(url), timeout=timeout)
        entry["latency_ms"] = round((time.monotonic() - started) * 1000.0, 1)
        if resp.status_code != 200:
            if resp.status_code in (401, 403):
                entry["reason"] = (
                    f"HTTP {resp.status_code}（协议端启用了 Token 鉴权，请核对 http_token）"
                )
            else:
                entry["reason"] = f"HTTP {resp.status_code}"
            return entry
        try:
            data = resp.json()
        except ValueError:
            entry["reason"] = "非 JSON 响应（可能不是 OneBot HTTP API）"
            return entry
        if not isinstance(data, dict) or not any(
            key in data for key in ("retcode", "status", "good", "online", "data")
        ):
            entry["reason"] = "响应不符合 OneBot 格式"
            return entry
        raw_payload = data.get("data")
        payload: dict[str, Any] = raw_payload if isinstance(raw_payload, dict) else data
        good = bool(payload.get("good", data.get("good", True)))
        online = bool(payload.get("online", data.get("online", True))) and good
        entry.update(
            ok=True,
            online=online,
            status="online" if online else "offline",
            reason="" if online else "接口可用但协议端报告离线",
        )
    except (asyncio.TimeoutError, httpx.TimeoutException):
        entry["reason"] = f"超时（{timeout:g}s）"
        entry["latency_ms"] = round((time.monotonic() - started) * 1000.0, 1)
    except Exception as exc:  # noqa: BLE001 - 单个端口失败不影响其他候选
        entry["reason"] = f"不可达（{type(exc).__name__}）"
        entry["latency_ms"] = round((time.monotonic() - started) * 1000.0, 1)
    return entry


async def detect_onebot_http_api(
    host: str | None = None,
    ports: Any = None,
    timeout: float = 0.8,
    token: str = "",
    hosts: Any = None,
) -> list[dict[str, Any]]:
    """并发探测候选主机/端口上的 OneBot v11 HTTP API（看板「自动检测」）。

    对每个候选地址请求 ``/get_status``：HTTP 200 且返回 OneBot 风格 JSON
    （含 retcode / status / good / online / data 之一）即视为可用候选。
    候选地址按「主机 × 端口」展开，顺序为主机优先、端口次之：
    默认主机为本机回环 ``127.0.0.1`` 及容器部署常见服务名 ``napcat`` /
    ``host.docker.internal``；默认端口 3000 / 3001 / 5700 / 6700。
    传入 ``host`` 只探测该主机；传入 ``hosts`` 可自定义候选主机列表。
    单个地址失败不影响其他候选。``token`` 非空时以 ``Authorization: Bearer``
    请求头携带（协议端启用鉴权时）。
    """
    timeout = max(0.2, min(float(timeout or 0.8), 5.0))
    targets = [
        (host_name, port, f"http://{host_name}:{port}/get_status")
        for host_name in _parse_hosts(host, hosts)
        for port in _parse_ports(ports)
    ]
    return list(
        await asyncio.gather(
            *(
                _probe_onebot_http(host_name, port, url, timeout, token)
                for host_name, port, url in targets
            )
        )
    )


class PlatformProbe:
    """对被监控端执行探活。

    Args:
        context: AstrBot Context（提供 get_platform_inst）。
        platform_id: 被监控平台实例 ID，如 'aiocqhttp'。
        http_status_url: 协议端 HTTP /get_status 完整 URL；为空则跳过方式 2。
        http_token: 协议端 HTTP API Token；非空时以 Authorization: Bearer 携带。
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
        http_token: str = "",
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
        self.http_token = str(http_token or "").strip()
        self.heartbeat_timeout = max(0, int(heartbeat_timeout))
        self.timeout = max(0.1, float(timeout))
        self.check_login_info = bool(check_login_info)
        self.watch_groups = [
            str(g).strip() for g in (watch_groups or []) if str(g).strip()
        ]
        self.group_idle_timeout = max(0.0, float(group_idle_timeout or 0.0))
        self.group_last_msg = group_last_msg if group_last_msg is not None else {}
        self.last_message_ts = 0.0
        # 最近一次实例探活识别到的适配器类型（用于区分 OneBot / 其它平台）。
        self._last_adapter = ""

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
                return await self._apply_extra_checks(result)
            last_reason = result.reason
        except asyncio.TimeoutError:
            last_reason = f"instance probe timed out ({self.timeout}s)"
        except Exception as exc:  # noqa: BLE001 - 内部接口不稳定，任何异常都降级
            last_reason = f"instance probe error: {type(exc).__name__}: {exc}"

        # 方式 2：协议端 HTTP /get_status（仅 OneBot 语义适配器）。
        # 非 OneBot 平台（telegram / discord 等）的 http_status_url 不适用，
        # 实例探活失败后直接进入心跳兜底。
        if self.http_status_url and self._last_adapter not in SUPPORTED_ADAPTERS:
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
        headers = _auth_headers(self.http_token)
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            if headers:
                resp = await client.get(url, headers=headers)
            else:
                resp = await client.get(url)
        if resp.status_code != 200:
            if resp.status_code in (401, 403):
                raise RuntimeError(
                    f"HTTP {resp.status_code}（Token 校验失败，请核对 http_token）"
                )
            raise RuntimeError(f"HTTP {resp.status_code}")
        data = resp.json()
        if not isinstance(data, dict):
            raise ValueError(f"expected JSON object, got {type(data).__name__}")
        return data

    async def _check_login_info(self) -> ProbeResult:
        """调用 OneBot get_login_info，确认仍有登录账号（未掉线/被挤下线）。"""
        data = await self._fetch_json(self._action_url("get_login_info"))
        raw_payload = data.get("data")
        payload: dict[str, Any] = raw_payload if isinstance(raw_payload, dict) else data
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
        if (
            self.check_login_info
            and self.http_status_url
            and self._last_adapter not in SUPPORTED_ADAPTERS
        ):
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
        """方式 1：通过平台实例探活。

        先按适配器类型（``meta().name``）分派专用检测器（Telegram / Discord /
        Slack / Satori / KOOK / 飞书 / 钉钉 / Misskey）；OneBot 或未识别类型的
        适配器继续沿用 ``get_client().call_action("get_status")``。
        """
        platform = self.context.get_platform_inst(self.platform_id)
        if platform is None:
            return ProbeResult(
                ok=False,
                method="instance",
                reason=f"platform instance '{self.platform_id}' not found",
            )

        self._last_adapter = adapter_type_of(platform)
        if self._last_adapter in SUPPORTED_ADAPTERS:
            health = await check_adapter_health(
                platform, self._last_adapter, self.timeout
            )
            if health is not None:
                return ProbeResult(
                    ok=health.online,
                    method="instance",
                    reason="" if health.online else health.reason,
                    detail={
                        "adapter": self._last_adapter,
                        "user_id": health.user_id,
                        "nickname": health.nickname,
                        "reason": health.reason,
                    },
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
        headers = _auth_headers(self.http_token)
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            if headers:
                resp = await client.get(self.http_status_url, headers=headers)
            else:
                resp = await client.get(self.http_status_url)
        if resp.status_code != 200:
            if resp.status_code in (401, 403):
                return ProbeResult(
                    ok=False,
                    method="http",
                    reason=(
                        f"/get_status HTTP {resp.status_code}"
                        "（Token 校验失败，请核对 http_token）"
                    ),
                )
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
        raw_payload = data.get("data")
        payload: dict[str, Any] = raw_payload if isinstance(raw_payload, dict) else data
        good = bool(payload.get("good", False))
        online = bool(payload.get("online", True))
        ok = good and online
        return ProbeResult(
            ok=ok,
            method="http",
            reason="" if ok else f"/get_status reports offline: {payload!r}"[:300],
            detail={"good": good, "online": online},
        )


@dataclass
class ServiceTargetSpec:
    """通用服务探活目标（HTTP 健康检查 / TCP 端口探测）。"""

    label: str
    kind: str  # http / tcp
    value: str


def parse_service_targets(raw: Any) -> tuple[list[ServiceTargetSpec], list[str]]:
    """解析 service_targets 配置为 (specs, errors)。

    每项格式：
      * ``名称=http://host/path`` —— HTTP GET，2xx/3xx 视为在线
      * ``名称=tcp://host:port``   —— TCP 连接成功视为在线
      * 省略名称时可只写 URL / host:port（名称自动取 host[:port]）
    配置非法项记入 errors（供 /wd_check 展示），不会阻断其它目标。
    """
    items: list[Any] = []
    if isinstance(raw, str):
        items = [x for x in raw.replace("；", "\n").splitlines()]
        if len(items) <= 1:
            items = [x for x in raw.replace("；", ",").replace(";", ",").split(",")]
    elif isinstance(raw, (list, tuple)):
        items = list(raw)
    specs: list[ServiceTargetSpec] = []
    errors: list[str] = []
    seen: set[str] = set()
    for item in items:
        text = str(item).strip()
        if not text:
            continue
        label, spec = "", text
        if "=" in text:
            label, spec = [x.strip() for x in text.split("=", 1)]
        low = spec.lower()
        kind, value = "", ""
        if low.startswith("http://") or low.startswith("https://"):
            kind, value = "http", spec
        elif low.startswith("tcp://"):
            kind, value = "tcp", spec[6:]
        elif ":" in spec:
            host_part, _, port_part = spec.rpartition(":")
            if host_part and port_part.isdigit():
                kind, value = "tcp", f"{host_part}:{port_part}"
        if not kind:
            errors.append(
                f"{text}（无法识别，应为 名称=http://... 或 名称=tcp://host:port）"
            )
            continue
        if kind == "tcp":
            host, sep, port_s = value.rpartition(":")
            if (
                not sep
                or not host
                or not port_s.isdigit()
                or not (1 <= int(port_s) <= 65535)
            ):
                errors.append(f"{text}（TCP 地址应为主机:端口，端口 1-65535）")
                continue
            value = f"{host}:{int(port_s)}"
        if not label:
            if kind == "http":
                label = value.split("://", 1)[1].split("/", 1)[0]
            else:
                label = value
        if not label:
            errors.append(f"{text}（缺少目标名称）")
            continue
        if label in seen:
            errors.append(f"{text}（名称重复：{label}）")
            continue
        seen.add(label)
        specs.append(ServiceTargetSpec(label=label, kind=kind, value=value))
    return specs, errors


class ServiceProbe:
    """通用服务探活（不依赖 OneBot / AstrBot 平台实例）。"""

    def __init__(
        self,
        spec: ServiceTargetSpec,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        self.spec = spec
        self.label = spec.label
        self.kind = spec.kind
        self.value = spec.value
        self.timeout = max(0.1, float(timeout))
        # 与 PlatformProbe 保持同名属性，便于多目标统一处理与展示。
        self.platform_id = spec.label

    async def probe(self) -> ProbeResult:
        method = "http_check" if self.kind == "http" else "tcp_check"
        try:
            if self.kind == "http":
                return await asyncio.wait_for(self._probe_http(), timeout=self.timeout)
            return await asyncio.wait_for(self._probe_tcp(), timeout=self.timeout)
        except asyncio.TimeoutError:
            return ProbeResult(
                ok=False,
                method=method,
                reason=f"timeout after {self.timeout}s",
            )
        except Exception as exc:  # noqa: BLE001 - 探活异常一律视为失败
            return ProbeResult(
                ok=False,
                method=method,
                reason=f"{type(exc).__name__}: {exc}"[:300],
            )

    async def _probe_http(self) -> ProbeResult:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.get(self.value)
        ok = 200 <= resp.status_code < 400
        return ProbeResult(
            ok=ok,
            method="http_check",
            reason="" if ok else f"HTTP {resp.status_code}",
            detail={"status_code": resp.status_code},
        )

    async def _probe_tcp(self) -> ProbeResult:
        host, _, port_s = self.value.rpartition(":")
        port = int(port_s)
        reader, writer = await asyncio.open_connection(host, port)
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:  # noqa: BLE001 - 关闭失败不影响判定
            pass
        del reader
        return ProbeResult(ok=True, method="tcp_check")
