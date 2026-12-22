"""非 OneBot 平台适配器专用探活（Telegram / Discord / Slack / Satori / KOOK / 飞书 / 钉钉 / Misskey）。

AstrBot 各平台适配器的内部属性与客户端 API 差异很大；本模块把差异隔离在一处，
供 ``PlatformProbe`` 在平台实例探活时按 ``meta().name`` 分派。原则：

* 只读适配器已暴露的属性与客户端方法，不发起重登录、不创建新连接；
* 所有网络调用受 timeout 上限约束（``asyncio.wait_for``）；
* 不直接 import astrbot（飞书 bot info 用 httpx 直连开放平台接口），便于单测与解耦。
"""

from __future__ import annotations

import asyncio
import inspect
from dataclasses import dataclass
from typing import Any
from typing import Awaitable
from typing import Callable

import httpx

#: OneBot 语义适配器（沿用 get_status / get_login_info 探活）。
ONEBOT_ADAPTERS: frozenset[str] = frozenset(
    {"aiocqhttp", "onebot", "onebot_v11", "napcat", "llonebot"}
)

#: 已提供专用探活器的适配器类型名（与 AstrBot meta().name 一致）。
SUPPORTED_ADAPTERS: tuple[str, ...] = (
    "telegram",
    "discord",
    "slack",
    "satori",
    "kook",
    "lark",
    "dingtalk",
    "misskey",
)

_FEISHU_OPEN_DOMAIN = "https://open.feishu.cn"
_LARK_OPEN_DOMAIN = "https://open.larksuite.com"
_TENANT_TOKEN_PATH = "/open-apis/auth/v3/tenant_access_token/internal"
_BOT_INFO_PATH = "/open-apis/bot/v3/info"


@dataclass
class AdapterHealth:
    """单个适配器的一次探活结论。"""

    online: bool
    reason: str
    user_id: str = ""
    nickname: str = ""


def adapter_type_of(platform: Any) -> str:
    """读取适配器类型名（``meta().name``，如 telegram / aiocqhttp）。

    取不到 meta 时回退到类名小写，保证探活不因单个适配器实现差异而中断。
    """
    meta = getattr(platform, "meta", None)
    if callable(meta):
        try:
            name = str(getattr(meta(), "name", "") or "").strip().lower()
        except Exception:  # noqa: BLE001 - meta 异常按类名回退
            name = ""
        if name:
            return name
    return type(platform).__name__.lower()


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _exc_text(prefix: str, exc: BaseException) -> str:
    return f"{prefix}: {type(exc).__name__}: {exc}"[:300]


async def _invoke(func: Callable[..., Any], *args: Any, timeout: float) -> Any:
    """调用同步或异步客户端方法：同步方法放线程池，整体受 timeout 限制。"""
    if inspect.iscoroutinefunction(func):
        return await asyncio.wait_for(func(*args), timeout=timeout)
    return await asyncio.wait_for(asyncio.to_thread(func, *args), timeout=timeout)


def _ws_closed(ws: Any) -> bool:
    """判断 websocket 是否已关闭（兼容 aiohttp / websockets 的 closed / close_code）。"""
    try:
        closed = getattr(ws, "closed", None)
        if closed is not None:
            return bool(closed)
        return getattr(ws, "close_code", None) is not None
    except Exception:  # noqa: BLE001 - 读取属性异常视为已关闭
        return True


def _payload_dict(value: Any) -> dict[str, Any]:
    """把 SDK 响应对象（如 SlackResponse）统一成字典。"""
    if isinstance(value, dict):
        return value
    data = getattr(value, "data", None)
    return data if isinstance(data, dict) else {}


# ----------------------------------------------------------------------
# 各平台检测器
# ----------------------------------------------------------------------
async def _check_telegram(platform: Any, timeout: float) -> AdapterHealth:
    get_client = getattr(platform, "get_client", None)
    if not callable(get_client):
        return AdapterHealth(False, "platform has no get_client()")
    client = get_client()
    get_me = getattr(client, "get_me", None)
    if not callable(get_me):
        return AdapterHealth(False, "telegram client has no get_me()")
    try:
        me = await _invoke(get_me, timeout=timeout)
    except (asyncio.TimeoutError, TimeoutError):
        return AdapterHealth(False, f"get_me timeout ({timeout:g}s)")
    except Exception as exc:  # noqa: BLE001 - 探活异常按离线处理
        return AdapterHealth(False, _exc_text("get_me failed", exc))
    user_id = getattr(me, "id", None)
    if user_id is None:
        return AdapterHealth(False, "get_me returned no id")
    nickname = _text(getattr(me, "full_name", "")) or _text(getattr(me, "username", ""))
    return AdapterHealth(
        True,
        f"get_me ok user_id={user_id}",
        user_id=str(user_id),
        nickname=nickname,
    )


async def _check_discord(platform: Any, timeout: float) -> AdapterHealth:
    client = getattr(platform, "client", None)
    if client is None:
        return AdapterHealth(False, "no discord client attr")
    is_ready = getattr(client, "is_ready", None)
    if callable(is_ready):
        try:
            ready = bool(is_ready())
        except Exception as exc:  # noqa: BLE001
            return AdapterHealth(False, _exc_text("is_ready failed", exc))
        if not ready:
            return AdapterHealth(False, "client not ready")
    user = getattr(client, "user", None)
    if user is not None:
        user_id = getattr(user, "id", "")
        return AdapterHealth(
            True,
            f"client.user available id={user_id}",
            user_id=str(user_id),
            nickname=str(user),
        )
    app_info_fn = getattr(client, "application_info", None)
    if not callable(app_info_fn):
        return AdapterHealth(False, "client not ready and no application_info()")
    try:
        app_info = await _invoke(app_info_fn, timeout=timeout)
    except (asyncio.TimeoutError, TimeoutError):
        return AdapterHealth(False, f"application_info timeout ({timeout:g}s)")
    except Exception as exc:  # noqa: BLE001
        return AdapterHealth(False, _exc_text("application_info failed", exc))
    bot_id = getattr(app_info, "id", None)
    if not bot_id:
        return AdapterHealth(False, "application_info returned no id")
    bot_name = _text(getattr(app_info, "name", ""))
    return AdapterHealth(
        True,
        f"application_info ok id={bot_id}",
        user_id=str(bot_id),
        nickname=bot_name,
    )


async def _check_slack(platform: Any, timeout: float) -> AdapterHealth:
    get_client = getattr(platform, "get_client", None)
    if not callable(get_client):
        return AdapterHealth(False, "platform has no get_client()")
    client = get_client()
    auth_test = getattr(client, "auth_test", None)
    if not callable(auth_test):
        return AdapterHealth(False, "slack client has no auth_test()")
    try:
        raw = await _invoke(auth_test, timeout=timeout)
    except (asyncio.TimeoutError, TimeoutError):
        return AdapterHealth(False, f"auth_test timeout ({timeout:g}s)")
    except Exception as exc:  # noqa: BLE001
        return AdapterHealth(False, _exc_text("auth_test failed", exc))
    auth_info = _payload_dict(raw)
    user_id = auth_info.get("user_id")
    if not user_id:
        return AdapterHealth(False, "auth_test returned invalid payload")
    nickname = _text(auth_info.get("team")) or _text(auth_info.get("user"))
    return AdapterHealth(
        True,
        f"auth_test ok user_id={user_id}",
        user_id=str(user_id),
        nickname=nickname,
    )


async def _check_satori(platform: Any, timeout: float) -> AdapterHealth:  # noqa: ARG001
    if not bool(getattr(platform, "running", False)):
        return AdapterHealth(False, "adapter not running")
    if not bool(getattr(platform, "ready_received", False)):
        return AdapterHealth(False, "ready not received")
    ws = getattr(platform, "ws", None)
    if ws is None or _ws_closed(ws):
        return AdapterHealth(False, "websocket closed")
    logins = getattr(platform, "logins", None)
    if isinstance(logins, (list, tuple)) and logins:
        login = logins[0]
        if isinstance(login, dict):
            user = login.get("user")
            if isinstance(user, dict) and user.get("id"):
                user_id = str(user.get("id"))
                nickname = _text(user.get("name")) or _text(login.get("platform"))
                return AdapterHealth(
                    True,
                    f"connected user_id={user_id}",
                    user_id=user_id,
                    nickname=nickname,
                )
    return AdapterHealth(False, "no login info from ready frame")


async def _check_kook(platform: Any, timeout: float) -> AdapterHealth:
    client = getattr(platform, "client", None)
    if client is None:
        return AdapterHealth(False, "no kook client attr")
    if not bool(getattr(client, "running", False)):
        return AdapterHealth(False, "client not running")
    if getattr(client, "ws", None) is None:
        return AdapterHealth(False, "ws not connected")
    get_bot_info = getattr(client, "get_bot_info", None)
    if not callable(get_bot_info):
        return AdapterHealth(False, "kook client has no get_bot_info()")
    try:
        await _invoke(get_bot_info, timeout=timeout)
    except (asyncio.TimeoutError, TimeoutError):
        return AdapterHealth(False, f"get_bot_info timeout ({timeout:g}s)")
    except Exception as exc:  # noqa: BLE001
        return AdapterHealth(False, _exc_text("get_bot_info failed", exc))
    bot_id = getattr(client, "bot_id", None)
    if not bot_id:
        return AdapterHealth(False, "get_bot_info returned no bot_id")
    nickname = _text(getattr(client, "bot_nickname", ""))
    return AdapterHealth(
        True,
        f"get_bot_info ok user_id={bot_id}",
        user_id=str(bot_id),
        nickname=nickname,
    )


def _lark_open_base(domain: str) -> str:
    normalized = (domain or "").strip().rstrip("/")
    if not normalized or normalized in {"feishu", _FEISHU_OPEN_DOMAIN}:
        return _FEISHU_OPEN_DOMAIN
    if normalized in {"lark", _LARK_OPEN_DOMAIN}:
        return _LARK_OPEN_DOMAIN
    return normalized


async def fetch_lark_bot_info(
    domain: str, app_id: str, app_secret: str, timeout: float
) -> tuple[str, str]:
    """调用飞书 /  Lark 开放平台接口取机器人信息，返回 ``(open_id, app_name)``。

    自实现（而非 import AstrBot 内部函数）以保持本模块零框架依赖；
    接口与 AstrBot ``sources/lark/bot_info.py`` 一致：先取 tenant_access_token，
    再查 /open-apis/bot/v3/info。
    """
    base = _lark_open_base(domain)
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(
            f"{base}{_TENANT_TOKEN_PATH}",
            json={"app_id": app_id, "app_secret": app_secret},
        )
        token_data = _payload_dict(resp.json())
        if int(token_data.get("code", -1) or -1) != 0:
            raise RuntimeError(_text(token_data.get("msg")) or "获取飞书访问令牌失败")
        token = _text(token_data.get("tenant_access_token"))
        if not token:
            raise RuntimeError("飞书访问令牌响应缺少 tenant_access_token")
        resp = await client.get(
            f"{base}{_BOT_INFO_PATH}",
            headers={"Authorization": f"Bearer {token}"},
        )
        bot_data = _payload_dict(resp.json())
        if int(bot_data.get("code", -1) or -1) != 0:
            raise RuntimeError(_text(bot_data.get("msg")) or "获取飞书机器人信息失败")
        bot = bot_data.get("bot")
        if not isinstance(bot, dict):
            raise RuntimeError("飞书机器人信息响应缺少 bot 字段")
        return _text(bot.get("open_id")), _text(bot.get("app_name"))


async def _check_lark(platform: Any, timeout: float) -> AdapterHealth:
    if str(getattr(platform, "connection_mode", "") or "").lower() == "socket":
        client = getattr(platform, "client", None)
        if client is not None and hasattr(client, "_conn") and client._conn is None:
            return AdapterHealth(False, "websocket client not connected")
    app_id = _text(getattr(platform, "appid", "")) or _text(
        getattr(platform, "app_id", "")
    )
    app_secret = _text(getattr(platform, "appsecret", "")) or _text(
        getattr(platform, "app_secret", "")
    )
    if not app_id or not app_secret:
        return AdapterHealth(False, "missing app_id / app_secret")
    domain = str(getattr(platform, "domain", "") or "")
    try:
        open_id, app_name = await fetch_lark_bot_info(
            domain, app_id, app_secret, timeout
        )
    except (asyncio.TimeoutError, TimeoutError):
        return AdapterHealth(False, f"request_bot_info timeout ({timeout:g}s)")
    except Exception as exc:  # noqa: BLE001
        return AdapterHealth(False, _exc_text("request_bot_info failed", exc))
    if not open_id:
        return AdapterHealth(False, "request_bot_info returned no open_id")
    return AdapterHealth(
        True,
        f"request_bot_info ok open_id={open_id}",
        user_id=open_id,
        nickname=app_name,
    )


async def _check_dingtalk(platform: Any, timeout: float) -> AdapterHealth:
    stream_client = getattr(platform, "client_", None)
    if stream_client is not None:
        ws = getattr(stream_client, "websocket", None)
        if ws is None:
            return AdapterHealth(False, "websocket not connected")
        if _ws_closed(ws):
            return AdapterHealth(False, "websocket closed")
    get_token = getattr(platform, "get_access_token", None)
    if not callable(get_token):
        return AdapterHealth(False, "platform has no get_access_token()")
    try:
        token = await _invoke(get_token, timeout=timeout)
    except (asyncio.TimeoutError, TimeoutError):
        return AdapterHealth(False, f"get_access_token timeout ({timeout:g}s)")
    except Exception as exc:  # noqa: BLE001
        return AdapterHealth(False, _exc_text("get_access_token failed", exc))
    if not token:
        return AdapterHealth(False, "get_access_token returned empty")
    return AdapterHealth(True, "get_access_token ok")


async def _check_misskey(platform: Any, timeout: float) -> AdapterHealth:
    get_client = getattr(platform, "get_client", None)
    if not callable(get_client):
        return AdapterHealth(False, "platform has no get_client()")
    client = get_client()
    get_current_user = getattr(client, "get_current_user", None)
    if not callable(get_current_user):
        return AdapterHealth(False, "misskey client has no get_current_user()")
    try:
        user_info = await _invoke(get_current_user, timeout=timeout)
    except (asyncio.TimeoutError, TimeoutError):
        return AdapterHealth(False, f"get_current_user timeout ({timeout:g}s)")
    except Exception as exc:  # noqa: BLE001
        return AdapterHealth(False, _exc_text("get_current_user failed", exc))
    if isinstance(user_info, dict) and user_info.get("id"):
        user_id = str(user_info.get("id"))
        nickname = _text(user_info.get("name")) or _text(user_info.get("username"))
        return AdapterHealth(
            True,
            f"get_current_user ok id={user_id}",
            user_id=user_id,
            nickname=nickname,
        )
    return AdapterHealth(False, "get_current_user returned invalid payload")


_CheckFn = Callable[[Any, float], Awaitable[AdapterHealth]]
_CHECKERS: dict[str, _CheckFn] = {
    "telegram": _check_telegram,
    "discord": _check_discord,
    "slack": _check_slack,
    "satori": _check_satori,
    "kook": _check_kook,
    "lark": _check_lark,
    "dingtalk": _check_dingtalk,
    "misskey": _check_misskey,
}


async def check_adapter_health(
    platform: Any, adapter: str, timeout: float
) -> AdapterHealth | None:
    """按适配器类型分派专用检测器；未支持的适配器返回 None（由调用方降级）。"""
    checker = _CHECKERS.get(str(adapter or "").strip().lower())
    if checker is None:
        return None
    try:
        health = await checker(platform, timeout)
    except (asyncio.TimeoutError, TimeoutError):
        health = AdapterHealth(False, f"probe timeout ({timeout:g}s)")
    except Exception as exc:  # noqa: BLE001 - 检测器内部异常一律按离线处理
        health = AdapterHealth(False, _exc_text("probe error", exc))
    health.reason = f"{adapter} {health.reason}"[:300]
    return health
