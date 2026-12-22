"""大模型账户余额查询（读取 AstrBot 已配置的 Provider，按厂商调用余额接口）。

AstrBot 本身不提供余额接口，但插件可经 ``context.get_all_providers()`` 拿到每个对话
Provider 的 ``provider_config``（合并后的 ``provider`` 预设 / ``api_base`` / ``key``）。
本模块只做纯逻辑与网络请求，不依赖 AstrBot，便于单测：

* 内置常见厂商适配器（DeepSeek / 小米 MiMo / Moonshot / SiliconFlow / OpenRouter），
  按 Provider 预设名、类型或 API 主机名自动匹配；
* 其他厂商通过配置 ``balance_custom`` 自定义：``名称=URL[|金额路径[|币种[|Token]]]``；
  省略 Token 时按名称或主机名自动匹配 AstrBot 已配置的 Provider 密钥；
* 金额路径省略时自动识别常见余额字段（``total_available`` / ``balance`` 等）；
* 所有请求异步（httpx），返回结果只含金额、密钥掩码与错误信息，**绝不返回密钥原文**。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import urlsplit

import httpx

DEFAULT_TIMEOUT = 10.0

# 金额展示用货币符号（未知币种原样显示代码）。
CURRENCY_SYMBOLS: dict[str, str] = {
    "CNY": "¥",
    "RMB": "¥",
    "USD": "$",
    "EUR": "€",
    "GBP": "£",
    "JPY": "JP¥",
    "HKD": "HK$",
}

# 自定义余额源自动识别金额时的候选字段（按优先级）。
_AMOUNT_HINT_KEYS = (
    "total_available",
    "total_available_balance",
    "totalBalance",
    "total_balance",
    "available_balance",
    "availableBalance",
    "balance",
    "remaining_balance",
    "remaining",
    "credits",
    "amount",
    "total",
)
_MAX_SCAN_NODES = 200


def _to_float(value: Any) -> float | None:
    """把接口返回值（数字或字符串）转成 float；无法转换返回 None。"""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", "")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _round2(value: Any) -> float | None:
    number = _to_float(value)
    return None if number is None else round(number, 2)


def _make_entry(
    currency: Any,
    total: Any,
    *,
    cash: Any = None,
    gifted: Any = None,
    frozen: Any = None,
    credit: Any = None,
    spent: Any = None,
    limit: Any = None,
) -> dict[str, Any]:
    """统一余额条目结构；未知字段为 None。"""
    return {
        "currency": str(currency or "CNY").strip().upper() or "CNY",
        "total": _round2(total),
        "cash": _round2(cash),
        "gifted": _round2(gifted),
        "frozen": _round2(frozen),
        "credit": _round2(credit),
        "spent": _round2(spent),
        "limit": _round2(limit),
    }


def format_money(amount: Any, currency: str = "CNY") -> str:
    """按货币符号格式化金额；未知币种显示 ``数字 CODE``。"""
    number = _to_float(amount)
    if number is None:
        return "—"
    code = str(currency or "CNY").strip().upper() or "CNY"
    sign = "-" if number < 0 else ""
    text = f"{abs(number):,.2f}"
    symbol = CURRENCY_SYMBOLS.get(code)
    return f"{sign}{symbol}{text}" if symbol else f"{sign}{text} {code}"


def key_hint(key: str) -> str:
    """密钥掩码：只保留末 4 位（短密钥更少），不暴露原文。"""
    text = str(key or "")
    if len(text) >= 8:
        return "…" + text[-4:]
    return "…" if text else ""


def _host(url: str) -> str:
    raw = str(url or "").strip()
    if not raw:
        return ""
    if "://" not in raw:
        raw = "https://" + raw
    try:
        return (urlsplit(raw).hostname or "").lower()
    except ValueError:
        return ""


# ---------------------------------------------------------------------------
# 内置厂商解析器
# ---------------------------------------------------------------------------


def _parse_balance_infos(
    payload: Any,
    *,
    total_key: str,
    cash_key: str = "",
    gifted_key: str = "",
    frozen_key: str = "",
    credit_key: str = "",
) -> list[dict[str, Any]]:
    infos = payload.get("balance_infos") if isinstance(payload, dict) else None
    if not isinstance(infos, list) or not infos:
        raise ValueError("响应缺少 balance_infos")
    entries: list[dict[str, Any]] = []
    for info in infos:
        if not isinstance(info, dict):
            continue
        total = _to_float(info.get(total_key))
        if total is None:
            continue
        entries.append(
            _make_entry(
                info.get("currency"),
                total,
                cash=info.get(cash_key) if cash_key else None,
                gifted=info.get(gifted_key) if gifted_key else None,
                frozen=info.get(frozen_key) if frozen_key else None,
                credit=info.get(credit_key) if credit_key else None,
            )
        )
    if not entries:
        raise ValueError(f"响应缺少余额字段 {total_key}")
    return entries


def _parse_deepseek(payload: Any) -> list[dict[str, Any]]:
    """DeepSeek ``GET /user/balance``：balance_infos[].total_balance。"""
    return _parse_balance_infos(
        payload,
        total_key="total_balance",
        cash_key="topped_up_balance",
        gifted_key="granted_balance",
    )


def _parse_mimo(payload: Any) -> list[dict[str, Any]]:
    """小米 MiMo ``GET /v1/platform/balance``：balance_infos[].total_available。"""
    return _parse_balance_infos(
        payload,
        total_key="total_available",
        cash_key="cash_balance",
        gifted_key="gift_balance",
        frozen_key="frozen_balance",
        credit_key="credit_available",
    )


def _parse_moonshot(payload: Any) -> list[dict[str, Any]]:
    """Moonshot ``GET /v1/users/me/balance``：data.available_balance。"""
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        raise ValueError("响应缺少 data")
    total = _to_float(data.get("available_balance"))
    if total is None:
        raise ValueError("响应缺少余额字段 available_balance")
    return [
        _make_entry(
            "CNY",
            total,
            cash=data.get("cash_balance"),
            gifted=data.get("voucher_balance"),
        )
    ]


def _parse_siliconflow(payload: Any) -> list[dict[str, Any]]:
    """SiliconFlow ``GET /v1/user/info``：data.totalBalance / balance。"""
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        raise ValueError("响应缺少 data")
    total = _to_float(data.get("totalBalance"))
    if total is None:
        total = _to_float(data.get("balance"))
    if total is None:
        raise ValueError("响应缺少余额字段 totalBalance")
    return [_make_entry("CNY", total, cash=data.get("chargeBalance"))]


def _parse_openrouter(payload: Any) -> list[dict[str, Any]]:
    """OpenRouter ``GET /api/v1/credits``：total_credits - total_usage。"""
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        raise ValueError("响应缺少 data")
    credits = _to_float(data.get("total_credits"))
    if credits is None:
        raise ValueError("响应缺少余额字段 total_credits")
    usage = _to_float(data.get("total_usage")) or 0.0
    return [_make_entry("USD", max(0.0, credits - usage), spent=usage, limit=credits)]


@dataclass(frozen=True)
class BalanceAdapter:
    """单个厂商的余额接口适配器。"""

    key: str
    label: str
    default_base: str
    url_path: str
    parse: Callable[[Any], list[dict[str, Any]]]
    aliases: tuple[str, ...]
    hosts: tuple[str, ...]
    use_origin: bool = False


ADAPTERS: tuple[BalanceAdapter, ...] = (
    BalanceAdapter(
        "deepseek",
        "DeepSeek",
        "https://api.deepseek.com",
        "/user/balance",
        _parse_deepseek,
        ("deepseek",),
        ("deepseek.com",),
        # DeepSeek 的 api_base 通常带 /v1，但余额接口在根路径。
        use_origin=True,
    ),
    BalanceAdapter(
        "xiaomi",
        "小米 MiMo",
        "https://api.xiaomimimo.com/v1",
        "/platform/balance",
        _parse_mimo,
        ("xiaomi", "mimo", "xiaomimimo"),
        ("xiaomimimo.com",),
    ),
    BalanceAdapter(
        "moonshot",
        "Moonshot",
        "https://api.moonshot.cn/v1",
        "/users/me/balance",
        _parse_moonshot,
        ("moonshot", "kimi"),
        ("moonshot.cn", "kimi.com"),
    ),
    BalanceAdapter(
        "siliconflow",
        "SiliconFlow",
        "https://api.siliconflow.cn/v1",
        "/user/info",
        _parse_siliconflow,
        ("siliconflow",),
        ("siliconflow.cn", "siliconflow.com"),
    ),
    BalanceAdapter(
        "openrouter",
        "OpenRouter",
        "https://openrouter.ai/api/v1",
        "/credits",
        _parse_openrouter,
        ("openrouter",),
        ("openrouter.ai",),
    ),
)


def find_adapter(
    preset: str = "", api_base: str = "", provider_type: str = ""
) -> BalanceAdapter | None:
    """按 Provider 预设名、类型名、API 主机名依次匹配内置适配器。"""
    preset_l = str(preset or "").strip().lower()
    type_l = str(provider_type or "").strip().lower()
    host = _host(api_base)
    if preset_l:
        for adapter in ADAPTERS:
            if any(alias in preset_l for alias in adapter.aliases):
                return adapter
    if type_l:
        for adapter in ADAPTERS:
            if any(alias in type_l for alias in adapter.aliases):
                return adapter
    if host:
        for adapter in ADAPTERS:
            if any(host == h or host.endswith("." + h) for h in adapter.hosts):
                return adapter
    return None


def adapter_url(adapter: BalanceAdapter, api_base: str = "") -> str:
    """拼出厂商余额接口 URL；api_base 留空时使用厂商默认地址。"""
    base = str(api_base or "").strip() or adapter.default_base
    if not base.lower().startswith(("http://", "https://")):
        base = "https://" + base
    if adapter.use_origin:
        parsed = urlsplit(base)
        base = f"{parsed.scheme}://{parsed.netloc}"
    return base.rstrip("/") + adapter.url_path


# ---------------------------------------------------------------------------
# 自定义余额源：名称=URL[|金额路径[|币种[|Token]]]
# ---------------------------------------------------------------------------


def _extract_path(data: Any, path: str) -> Any:
    """按点路径取值，支持 ``a.b[0].c`` 形式；找不到抛 ValueError。"""
    current = data
    for raw_part in str(path).split("."):
        part = raw_part.strip()
        if not part:
            continue
        indexes: list[int] = []
        while "[" in part:
            head, _, rest = part.partition("[")
            idx_text, sep, rest = rest.partition("]")
            part = head
            if not sep:
                raise ValueError(f"路径格式错误：{path}")
            try:
                indexes.append(int(idx_text))
            except ValueError as exc:
                raise ValueError(f"路径下标不是数字：{path}") from exc
        if part:
            if not isinstance(current, dict) or part not in current:
                raise ValueError(f"路径不存在：{path}")
            current = current[part]
        for idx in indexes:
            if not isinstance(current, list) or not (
                -len(current) <= idx < len(current)
            ):
                raise ValueError(f"路径下标越界：{path}")
            current = current[idx]
    return current


def _auto_detect_amount(payload: Any) -> float:
    """广度优先找第一个命中常见余额字段名的数字。"""
    queue: list[Any] = [payload]
    scanned = 0
    while queue and scanned < _MAX_SCAN_NODES:
        node = queue.pop(0)
        scanned += 1
        if isinstance(node, dict):
            for key in _AMOUNT_HINT_KEYS:
                if key in node:
                    value = _to_float(node[key])
                    if value is not None:
                        return value
            for value in node.values():
                if isinstance(value, (dict, list)):
                    queue.append(value)
        elif isinstance(node, list):
            for value in node[:20]:
                if isinstance(value, (dict, list)):
                    queue.append(value)
    raise ValueError("未能自动识别余额字段，请用 |金额路径 指定")


def parse_custom_balance(
    payload: Any, amount_path: str = "", currency: str = "CNY"
) -> list[dict[str, Any]]:
    """解析自定义余额接口的 JSON 响应。"""
    if amount_path:
        value = _extract_path(payload, amount_path)
        total = _to_float(value)
        if total is None:
            raise ValueError(f"金额路径不是数字：{amount_path}")
    else:
        total = _auto_detect_amount(payload)
    return [_make_entry(currency, total)]


def match_provider_for_source(
    name: str, url: str, providers: list[dict[str, Any]]
) -> dict[str, Any] | None:
    """为自定义余额源匹配 AstrBot Provider：先精确名称，再主机名/包含匹配。"""
    name_l = str(name or "").strip().lower()
    host = _host(url)

    def _names(prov: dict[str, Any]) -> set[str]:
        return {
            str(prov.get("id") or "").lower(),
            str(prov.get("name") or "").lower(),
            str(prov.get("preset") or "").lower(),
            str(prov.get("model") or "").lower(),
        } - {""}

    for prov in providers:
        if not prov.get("keys"):
            continue
        if name_l and name_l in _names(prov):
            return prov
    fallback: dict[str, Any] | None = None
    for prov in providers:
        if not prov.get("keys"):
            continue
        p_host = _host(prov.get("api_base", ""))
        if host and p_host and host == p_host:
            fallback = fallback or prov
            continue
        preset = str(prov.get("preset") or "").lower()
        if name_l and preset and (name_l in preset or preset in name_l):
            fallback = fallback or prov
    return fallback


def parse_custom_source(
    entry: str, providers: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """解析一条 ``balance_custom`` 配置；非法时抛 ValueError。"""
    text = str(entry or "").strip()
    if not text:
        raise ValueError("空条目")
    if "=" not in text:
        raise ValueError("格式应为 名称=URL[|金额路径[|币种[|Token]]]")
    name_part, _, rest = text.partition("=")
    name = name_part.strip()
    body = rest.strip()
    if not name or not body:
        raise ValueError("格式应为 名称=URL[|金额路径[|币种[|Token]]]")
    parts = [item.strip() for item in body.split("|")]
    url = parts[0]
    if not url.lower().startswith(("http://", "https://")):
        raise ValueError("URL 需以 http:// 或 https:// 开头")
    amount_path = parts[1] if len(parts) > 1 else ""
    currency = (parts[2] if len(parts) > 2 and parts[2] else "CNY").upper()
    token = parts[3] if len(parts) > 3 else ""
    keys: list[str] = []
    matched_id = ""
    if token:
        keys = [token]
    else:
        matched = match_provider_for_source(name, url, providers or [])
        if matched:
            keys = [
                str(k).strip() for k in (matched.get("keys") or []) if str(k).strip()
            ]
            matched_id = str(matched.get("id") or "")
    if not keys:
        raise ValueError(
            "未找到 Token（请在末尾追加 |金额路径|币种|Token，或名称与已配置的提供商一致）"
        )
    return {
        "id": matched_id or f"custom:{name}",
        "name": name,
        "url": url,
        "amount_path": amount_path,
        "currency": currency,
        "keys": keys,
        "matched_provider": matched_id,
    }


# ---------------------------------------------------------------------------
# 查询任务构造与执行
# ---------------------------------------------------------------------------


@dataclass
class BalanceQuery:
    """一次余额查询任务（一个 Provider 可携带多个 Key）。"""

    id: str
    name: str
    vendor: str
    vendor_label: str
    model: str = ""
    api_base: str = ""
    url: str = ""
    keys: list[str] | None = None
    source: str = "provider"
    amount_path: str = ""
    currency: str = "CNY"
    adapter: BalanceAdapter | None = None


def _norm_providers(providers: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw in providers or []:
        if not isinstance(raw, dict):
            continue
        pid = str(raw.get("id") or raw.get("preset") or "").strip()
        if not pid or pid in seen:
            continue
        raw_keys = raw.get("keys") or []
        if isinstance(raw_keys, str):
            raw_keys = [raw_keys]
        keys = [str(k).strip() for k in raw_keys if str(k).strip()]
        out.append(
            {
                "id": pid,
                "name": str(raw.get("name") or pid),
                "preset": str(raw.get("preset") or ""),
                "type": str(raw.get("type") or ""),
                "api_base": str(raw.get("api_base") or ""),
                "model": str(raw.get("model") or ""),
                "keys": keys,
            }
        )
        seen.add(pid)
    return out


def build_balance_queries(
    providers: list[dict[str, Any]] | None,
    custom_entries: list[str] | None = None,
) -> tuple[list[BalanceQuery], list[dict[str, Any]], list[str]]:
    """把 AstrBot Provider 与自定义余额源转成查询任务。

    Returns:
        ``(queries, unsupported, errors)``：待查询任务、无内置适配器的 Provider、
        自定义条目解析错误。自定义源命中某个 Provider 时，该 Provider 不再走内置
        适配器（视为覆盖）。自定义源排在前面。
    """
    provs = _norm_providers(providers)
    queries: list[BalanceQuery] = []
    unsupported: list[dict[str, Any]] = []
    errors: list[str] = []
    covered: set[str] = set()
    for raw in custom_entries or []:
        text = str(raw or "").strip()
        if not text:
            continue
        try:
            spec = parse_custom_source(text, provs)
        except ValueError as exc:
            errors.append(f"{text}：{exc}")
            continue
        matched_id = str(spec.get("matched_provider") or "")
        if matched_id:
            covered.add(matched_id)
        queries.append(
            BalanceQuery(
                id=str(spec["id"]),
                name=str(spec["name"]),
                vendor="custom",
                vendor_label="自定义",
                url=str(spec["url"]),
                keys=list(spec["keys"]),
                source="custom",
                amount_path=str(spec.get("amount_path") or ""),
                currency=str(spec.get("currency") or "CNY"),
            )
        )
    for prov in provs:
        if prov["id"] in covered:
            continue
        adapter = find_adapter(prov["preset"], prov["api_base"], prov["type"])
        if adapter is None:
            unsupported.append(prov)
            continue
        queries.append(
            BalanceQuery(
                id=prov["id"],
                name=prov["name"],
                vendor=adapter.key,
                vendor_label=adapter.label,
                model=prov["model"],
                api_base=prov["api_base"],
                url=adapter_url(adapter, prov["api_base"]),
                keys=list(prov["keys"]),
                source="provider",
                adapter=adapter,
            )
        )
    return queries, unsupported, errors


def _error_text(exc: Exception) -> str:
    """把异常转成简短可读的错误描述（不含请求头/密钥）。"""
    if isinstance(exc, httpx.TimeoutException):
        return "请求超时"
    if isinstance(exc, httpx.ConnectError):
        return f"连接失败：{exc}" if str(exc) else "连接失败"
    message = str(exc).strip()
    return message or type(exc).__name__


def unsupported_result(prov: dict[str, Any]) -> dict[str, Any]:
    """无内置适配器的 Provider 占位结果（前端/命令提示可自定义接口）。"""
    return {
        "id": str(prov.get("id") or ""),
        "name": str(prov.get("name") or prov.get("id") or ""),
        "vendor": "",
        "vendor_label": "",
        "model": str(prov.get("model") or ""),
        "source": "provider",
        "supported": False,
        "ok": False,
        "error": "暂不支持自动查询",
        "checked_at": time.time(),
        "balances": [],
        "accounts": [],
        "keys_total": len(prov.get("keys") or []),
        "keys_ok": 0,
    }


def failed_result(query: BalanceQuery, error: str) -> dict[str, Any]:
    """查询任务整体失败时的结果（例如协程异常）。"""
    return {
        "id": query.id,
        "name": query.name,
        "vendor": query.vendor,
        "vendor_label": query.vendor_label,
        "model": query.model,
        "source": query.source,
        "supported": True,
        "ok": False,
        "error": str(error or "未知错误"),
        "checked_at": time.time(),
        "balances": [],
        "accounts": [],
        "keys_total": len(query.keys or []),
        "keys_ok": 0,
    }


async def query_balance(
    query: BalanceQuery, timeout: float = DEFAULT_TIMEOUT
) -> dict[str, Any]:
    """查询一个 Provider（逐个 Key 请求余额接口）并返回脱敏结果。"""
    result = failed_result(query, "")
    result["error"] = ""
    keys = [str(k).strip() for k in (query.keys or []) if str(k).strip()]
    result["keys_total"] = len(keys)
    if not keys:
        result["error"] = "未找到 API Key"
        return result
    accounts: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=timeout) as client:
        for key in keys:
            account: dict[str, Any] = {
                "hint": key_hint(key),
                "ok": False,
                "error": "",
                "balances": [],
            }
            headers = {
                "Authorization": f"Bearer {key}",
                "Accept": "application/json",
            }
            try:
                resp = await client.get(query.url, headers=headers)
                status = int(getattr(resp, "status_code", 0) or 0)
                if status in (401, 403):
                    raise ValueError(f"HTTP {status}（API Key 无效或无权限）")
                if status >= 400:
                    raise ValueError(f"HTTP {status}")
                payload = resp.json()
                if query.vendor == "custom":
                    balances = parse_custom_balance(
                        payload, query.amount_path, query.currency
                    )
                elif query.adapter is not None:
                    balances = query.adapter.parse(payload)
                else:
                    raise ValueError("未匹配到余额接口适配器")
                account["balances"] = balances
                account["ok"] = True
            except Exception as exc:  # noqa: BLE001 - 单个 Key 失败不影响其他 Key
                account["error"] = _error_text(exc)
            accounts.append(account)
    ok_accounts = [acc for acc in accounts if acc["ok"]]
    result["accounts"] = accounts
    result["keys_ok"] = len(ok_accounts)
    result["ok"] = bool(ok_accounts)
    if ok_accounts:
        result["balances"] = ok_accounts[0]["balances"]
    else:
        result["error"] = accounts[0]["error"] if accounts else "未知错误"
    result["checked_at"] = time.time()
    return result
