"""模型余额查询测试（v1.4.5）。"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from astrbot.api.star import StarTools  # noqa: E402
from astrbot_plugin_qq_watchdog import balance as bal_mod  # noqa: E402
from astrbot_plugin_qq_watchdog.balance import (  # noqa: E402
    BalanceQuery,
    adapter_url,
    build_balance_queries,
    find_adapter,
    format_money,
    key_hint,
    parse_custom_balance,
    parse_custom_source,
    query_balance,
)
from astrbot_plugin_qq_watchdog.main import QQWatchdogPlugin  # noqa: E402


# ---------------------------------------------------------------------------
# 桩对象
# ---------------------------------------------------------------------------


class FakeResponse:
    def __init__(self, status_code: int = 200, payload=None):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


class RecordingClient:
    """记录每次 GET 的 URL 与请求头，由类属性 handler 返回响应。"""

    calls: list[tuple[str, dict]] = []
    handler = None

    def __init__(self, *args, timeout=None, **kwargs):  # noqa: ARG002
        self.timeout = timeout

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args) -> bool:  # noqa: ANN002
        return False

    async def get(self, url: str, headers: dict | None = None):
        RecordingClient.calls.append((url, dict(headers or {})))
        handler = RecordingClient.handler
        if handler is None:
            raise ConnectionError("no handler")
        result = handler(url, headers or {})
        if isinstance(result, Exception):
            raise result
        return result


def _patch_client(monkeypatch, handler) -> None:
    RecordingClient.calls = []
    RecordingClient.handler = staticmethod(handler)
    monkeypatch.setattr(bal_mod.httpx, "AsyncClient", RecordingClient)


DEEPSEEK_KEY = "sk-deepseek-1234567890"
DEEPSEEK_PAYLOAD = {
    "is_available": True,
    "balance_infos": [
        {
            "currency": "CNY",
            "total_balance": "110.00",
            "granted_balance": "10.00",
            "topped_up_balance": "100.00",
        }
    ],
}


def deepseek_provider(key: str = DEEPSEEK_KEY) -> dict:
    return {
        "id": "deepseek/deepseek-v4-flash",
        "name": "deepseek/deepseek-v4-flash",
        "preset": "deepseek",
        "type": "openai_chat_completion",
        "api_base": "https://api.deepseek.com/v1",
        "model": "deepseek-v4-flash",
        "keys": [key],
    }


class FakeProviderInstance:
    def __init__(self, provider_config: dict, keys: list[str] | None = None) -> None:
        self.provider_config = provider_config
        self.model_name = provider_config.get("model", "")
        self._keys = list(
            keys if keys is not None else provider_config.get("key") or []
        )

    def get_keys(self) -> list[str]:
        return list(self._keys)


class FakeMeta:
    def __init__(self, pid: str = "aiocqhttp", name: str = "aiocqhttp") -> None:
        self.id = pid
        self.name = name


class FakeInst:
    def meta(self):
        return FakeMeta()


class FakePM:
    platform_insts = [FakeInst()]


class FakeContext:
    def __init__(self, providers: list | None = None) -> None:
        self.platform_manager = FakePM()
        self.registered_web_apis: list = []
        self.providers = list(providers or [])

    async def get_locale(self, umo=None) -> str:  # noqa: ARG002
        return "zh-CN"

    def get_platform_inst(self, platform_id):  # noqa: ARG002
        return None

    def register_web_api(self, route, handler, methods, desc) -> None:  # noqa: ARG002
        self.registered_web_apis.append(route)

    def get_all_providers(self) -> list:
        return list(self.providers)


class FakeConfig(dict):
    def save_config(self) -> None:
        self["_saved"] = True


class FakeEvent:
    unified_msg_origin = "webchat:FriendMessage:tester"

    def plain_result(self, text: str) -> str:
        return text

    def is_admin(self) -> bool:
        return True


def make_plugin(tmp_path, monkeypatch, ctx: FakeContext, cfg: dict | None = None):
    monkeypatch.setattr(
        StarTools, "get_data_dir", classmethod(lambda cls, n=None: tmp_path)
    )
    return QQWatchdogPlugin(ctx, config=FakeConfig(cfg or {}))


async def _collect_cmd(plugin: QQWatchdogPlugin, event: FakeEvent) -> str:
    chunks = []
    async for item in plugin.cmd_balance(event):
        chunks.append(str(item))
    return "".join(chunks)


# ---------------------------------------------------------------------------
# 适配器与解析
# ---------------------------------------------------------------------------


def test_find_adapter_by_preset_type_and_host() -> None:
    assert find_adapter(preset="deepseek").key == "deepseek"
    assert find_adapter(preset="xiaomi").key == "xiaomi"
    assert find_adapter(provider_type="xiaomi_chat_completion").key == "xiaomi"
    assert find_adapter(api_base="https://api.deepseek.com/v1").key == "deepseek"
    assert find_adapter(api_base="https://api.moonshot.cn/v1").key == "moonshot"
    assert find_adapter(api_base="https://api.siliconflow.cn/v1").key == "siliconflow"
    assert find_adapter(api_base="https://openrouter.ai/api/v1").key == "openrouter"
    assert find_adapter(api_base="https://api.xiaomimimo.com/v1").key == "xiaomi"
    assert find_adapter(preset="openai", api_base="https://api.openai.com/v1") is None


def test_adapter_urls() -> None:
    deepseek = find_adapter(preset="deepseek")
    assert deepseek is not None
    assert (
        adapter_url(deepseek, "https://api.deepseek.com/v1")
        == "https://api.deepseek.com/user/balance"
    )
    assert adapter_url(deepseek, "") == "https://api.deepseek.com/user/balance"
    xiaomi = find_adapter(preset="xiaomi")
    assert xiaomi is not None
    assert (
        adapter_url(xiaomi, "https://api.xiaomimimo.com/v1")
        == "https://api.xiaomimimo.com/v1/platform/balance"
    )
    moonshot = find_adapter(preset="moonshot")
    assert moonshot is not None
    assert (
        adapter_url(moonshot, "https://api.moonshot.cn/v1")
        == "https://api.moonshot.cn/v1/users/me/balance"
    )


def test_parse_deepseek_and_mimo_balance_infos() -> None:
    ds = bal_mod._parse_deepseek(DEEPSEEK_PAYLOAD)
    assert ds == [
        {
            "currency": "CNY",
            "total": 110.0,
            "cash": 100.0,
            "gifted": 10.0,
            "frozen": None,
            "credit": None,
            "spent": None,
            "limit": None,
        }
    ]
    mimo = bal_mod._parse_mimo(
        {
            "object": "balance",
            "is_available": True,
            "balance_infos": [
                {
                    "currency": "CNY",
                    "cash_balance": "100.50",
                    "gift_balance": "20.00",
                    "frozen_balance": "0.00",
                    "credit_limit": "500.00",
                    "credit_available": "380.00",
                    "total_available": "500.50",
                }
            ],
        }
    )
    assert mimo[0]["total"] == 500.5
    assert mimo[0]["cash"] == 100.5
    assert mimo[0]["gifted"] == 20.0
    assert mimo[0]["credit"] == 380.0
    assert mimo[0]["frozen"] == 0.0


def test_parse_moonshot_siliconflow_openrouter() -> None:
    moonshot = bal_mod._parse_moonshot(
        {
            "code": 0,
            "data": {
                "available_balance": 88.5,
                "cash_balance": 80.0,
                "voucher_balance": 8.5,
            },
        }
    )
    assert moonshot[0]["total"] == 88.5
    assert moonshot[0]["cash"] == 80.0
    assert moonshot[0]["gifted"] == 8.5

    silicon = bal_mod._parse_siliconflow(
        {
            "code": 20000,
            "data": {
                "balance": "12.30",
                "chargeBalance": "10.00",
                "totalBalance": "12.30",
            },
        }
    )
    assert silicon[0]["total"] == 12.3
    assert silicon[0]["cash"] == 10.0

    openrouter = bal_mod._parse_openrouter(
        {"data": {"total_credits": 10.0, "total_usage": 2.5}}
    )
    assert openrouter[0]["total"] == 7.5
    assert openrouter[0]["spent"] == 2.5
    assert openrouter[0]["limit"] == 10.0
    assert openrouter[0]["currency"] == "USD"


def test_parse_balance_infos_rejects_missing_fields() -> None:
    with pytest.raises(ValueError):
        bal_mod._parse_deepseek({"balance_infos": []})
    with pytest.raises(ValueError):
        bal_mod._parse_deepseek({"balance_infos": [{"currency": "CNY"}]})
    with pytest.raises(ValueError):
        bal_mod._parse_moonshot({"data": {}})


def test_custom_balance_path_and_auto_detect() -> None:
    payload = {
        "code": 0,
        "data": {"balance_infos": [{"total_available": "12.5"}]},
    }
    entries = parse_custom_balance(
        payload, "data.balance_infos[0].total_available", "USD"
    )
    assert entries[0]["total"] == 12.5
    assert entries[0]["currency"] == "USD"

    # 路径为空：自动识别常见余额字段
    assert parse_custom_balance({"balance": "8.8"})[0]["total"] == 8.8
    assert (
        parse_custom_balance(
            {"data": {"totalBalance": "3.14", "chargeBalance": "3.14"}}
        )[0]["total"]
        == 3.14
    )
    assert (
        parse_custom_balance({"data": {"balance_infos": [{"total_available": 5}]}})[0][
            "total"
        ]
        == 5.0
    )
    with pytest.raises(ValueError):
        parse_custom_balance({"foo": "bar"})
    with pytest.raises(ValueError):
        parse_custom_balance({"a": {"b": "not-number"}}, "a.b")
    with pytest.raises(ValueError):
        parse_custom_balance({}, "a.b")


def test_parse_custom_source_formats() -> None:
    prov = {
        "id": "myvendor/pro",
        "name": "myvendor/pro",
        "preset": "myvendor",
        "api_base": "https://api.myvendor.com/v1",
        "model": "pro",
        "keys": ["sk-my-vendor-123456"],
    }
    spec = parse_custom_source(
        "MyVendor=https://api.myvendor.com/user/balance|data.balance|USD", [prov]
    )
    assert spec["id"] == "myvendor/pro"
    assert spec["keys"] == ["sk-my-vendor-123456"]
    assert spec["amount_path"] == "data.balance"
    assert spec["currency"] == "USD"

    explicit = parse_custom_source(
        "Other=https://x.example/bal|data.total||tok-123", []
    )
    assert explicit["keys"] == ["tok-123"]
    assert explicit["currency"] == "CNY"
    assert explicit["id"] == "custom:Other"

    with pytest.raises(ValueError):
        parse_custom_source("bad-format")
    with pytest.raises(ValueError):
        parse_custom_source("NoToken=https://api.unknown.com/balance", [])
    with pytest.raises(ValueError):
        parse_custom_source("BadUrl=ftp://x", [])
    with pytest.raises(ValueError):
        parse_custom_source("", [])


def test_build_queries_override_and_unsupported() -> None:
    openai_prov = {
        "id": "openai/gpt",
        "name": "openai/gpt",
        "preset": "openai",
        "api_base": "https://api.openai.com/v1",
        "model": "gpt",
        "keys": ["sk-openai-123"],
    }
    queries, unsupported, errors = build_balance_queries(
        [deepseek_provider(), openai_prov], ["bad-entry"]
    )
    assert [q.id for q in queries] == ["deepseek/deepseek-v4-flash"]
    assert [u["id"] for u in unsupported] == ["openai/gpt"]
    assert len(errors) == 1 and "bad-entry" in errors[0]

    # 自定义源命中已有 Provider 时覆盖内置适配器
    custom = (
        "deepseek/deepseek-v4-flash=https://api.deepseek.com/user/balance"
        "|balance_infos[0].total_balance"
    )
    queries2, unsupported2, errors2 = build_balance_queries(
        [deepseek_provider()], [custom]
    )
    assert errors2 == [] and unsupported2 == []
    assert len(queries2) == 1
    assert queries2[0].vendor == "custom"
    assert queries2[0].id == "deepseek/deepseek-v4-flash"
    assert queries2[0].keys == [DEEPSEEK_KEY]


def test_format_money_and_key_hint() -> None:
    assert format_money(1234.5, "CNY") == "¥1,234.50"
    assert format_money("7.5", "USD") == "$7.50"
    assert format_money(-2, "EUR") == "-€2.00"
    assert format_money(3, "XYZ") == "3.00 XYZ"
    assert format_money(None, "CNY") == "—"
    assert key_hint("sk-1234567890") == "…7890"
    assert key_hint("short") == "…"
    assert key_hint("") == ""


# ---------------------------------------------------------------------------
# 网络查询
# ---------------------------------------------------------------------------


def _deepseek_handler(url: str, headers: dict):
    if headers.get("Authorization") != f"Bearer {DEEPSEEK_KEY}":
        return FakeResponse(403, {"error": "forbidden"})
    return FakeResponse(200, DEEPSEEK_PAYLOAD)


def test_query_balance_deepseek_success(monkeypatch) -> None:
    _patch_client(monkeypatch, _deepseek_handler)
    adapter = find_adapter(preset="deepseek")
    query = BalanceQuery(
        id="deepseek/deepseek-v4-flash",
        name="deepseek/deepseek-v4-flash",
        vendor="deepseek",
        vendor_label="DeepSeek",
        url="https://api.deepseek.com/user/balance",
        keys=[DEEPSEEK_KEY],
        adapter=adapter,
    )
    result = asyncio.run(query_balance(query))
    assert result["ok"] is True
    assert result["keys_total"] == 1 and result["keys_ok"] == 1
    assert result["balances"][0]["total"] == 110.0
    assert result["accounts"][0]["hint"] == "…7890"
    raw = json.dumps(result, ensure_ascii=False)
    assert DEEPSEEK_KEY not in raw
    assert RecordingClient.calls[0][0] == "https://api.deepseek.com/user/balance"
    assert RecordingClient.calls[0][1]["Authorization"] == f"Bearer {DEEPSEEK_KEY}"


def test_query_balance_auth_failure_and_multi_key(monkeypatch) -> None:
    bad_key = "sk-bad-key-00000000"
    good_key = "sk-good-key-11111111"

    def handler(url, headers):  # noqa: ARG001
        if headers.get("Authorization") == f"Bearer {good_key}":
            return FakeResponse(200, DEEPSEEK_PAYLOAD)
        return FakeResponse(401, {"error": "unauthorized"})

    _patch_client(monkeypatch, handler)
    adapter = find_adapter(preset="deepseek")
    query = BalanceQuery(
        id="deepseek/deepseek-v4-flash",
        name="deepseek/deepseek-v4-flash",
        vendor="deepseek",
        vendor_label="DeepSeek",
        url="https://api.deepseek.com/user/balance",
        keys=[bad_key, good_key],
        adapter=adapter,
    )
    result = asyncio.run(query_balance(query))
    assert result["ok"] is True
    assert result["keys_total"] == 2 and result["keys_ok"] == 1
    assert result["accounts"][0]["ok"] is False
    assert "401" in result["accounts"][0]["error"]
    assert result["accounts"][1]["ok"] is True
    assert result["balances"][0]["total"] == 110.0
    raw = json.dumps(result, ensure_ascii=False)
    assert bad_key not in raw and good_key not in raw

    # 全部 Key 失败
    _patch_client(monkeypatch, lambda url, headers: FakeResponse(401, {}))
    failed = asyncio.run(query_balance(query))
    assert failed["ok"] is False
    assert failed["keys_ok"] == 0
    assert "401" in failed["error"]


def test_query_balance_custom_source_and_no_key(monkeypatch) -> None:
    def handler(url, headers):  # noqa: ARG001
        return FakeResponse(200, {"data": {"balance": "66.6"}})

    _patch_client(monkeypatch, handler)
    query = BalanceQuery(
        id="custom:MyVendor",
        name="MyVendor",
        vendor="custom",
        vendor_label="自定义",
        url="https://api.example.com/balance",
        keys=["tok-secret-abcdef"],
        source="custom",
        amount_path="data.balance",
        currency="USD",
    )
    result = asyncio.run(query_balance(query))
    assert result["ok"] is True
    assert result["balances"][0]["total"] == 66.6
    assert result["balances"][0]["currency"] == "USD"

    RecordingClient.calls = []
    empty = asyncio.run(
        query_balance(
            BalanceQuery(
                id="x",
                name="x",
                vendor="custom",
                vendor_label="自定义",
                url="https://api.example.com/balance",
                keys=[],
            )
        )
    )
    assert empty["ok"] is False
    assert "API Key" in empty["error"]
    assert RecordingClient.calls == []


def test_query_balance_timeout_reports_error(monkeypatch) -> None:
    def handler(url, headers):  # noqa: ARG001
        raise TimeoutError("timed out")

    _patch_client(monkeypatch, handler)
    adapter = find_adapter(preset="deepseek")
    query = BalanceQuery(
        id="deepseek/x",
        name="deepseek/x",
        vendor="deepseek",
        vendor_label="DeepSeek",
        url="https://api.deepseek.com/user/balance",
        keys=[DEEPSEEK_KEY],
        adapter=adapter,
    )
    result = asyncio.run(query_balance(query))
    assert result["ok"] is False
    assert result["error"] == "timed out"


# ---------------------------------------------------------------------------
# 插件集成：缓存 / 看板 / 命令 / 低余额告警
# ---------------------------------------------------------------------------


def _deepseek_instance(key: str = DEEPSEEK_KEY) -> FakeProviderInstance:
    return FakeProviderInstance(
        {
            "id": "deepseek/deepseek-v4-flash",
            "provider": "deepseek",
            "type": "openai_chat_completion",
            "api_base": "https://api.deepseek.com/v1",
            "model": "deepseek-v4-flash",
            "enable": True,
            "key": [key],
        }
    )


def test_plugin_refresh_balance_payload_and_cache(tmp_path, monkeypatch) -> None:
    _patch_client(monkeypatch, _deepseek_handler)
    ctx = FakeContext(providers=[_deepseek_instance()])
    p = make_plugin(tmp_path, monkeypatch, ctx)

    payload = asyncio.run(p._refresh_balance(force=True))
    assert payload["enabled"] is True
    assert payload["updated_at"] > 0
    assert payload["stale"] is False
    item = payload["providers"][0]
    assert item["id"] == "deepseek/deepseek-v4-flash"
    assert item["vendor"] == "deepseek" and item["vendor_label"] == "DeepSeek"
    assert item["balances"][0]["total"] == 110.0
    assert DEEPSEEK_KEY not in json.dumps(payload, ensure_ascii=False)
    assert len(RecordingClient.calls) == 1

    # 未到期且未强制刷新 → 直接复用缓存，不再请求
    asyncio.run(p._refresh_balance())
    assert len(RecordingClient.calls) == 1

    # 看板数据包含余额快照
    dashboard = p._dashboard_payload()
    assert dashboard["balance"]["providers"][0]["balances"][0]["total"] == 110.0

    # 手动刷新动作
    action = asyncio.run(p._dashboard_action({"action": "refresh_balance"}))
    assert action["ok"] is True
    assert len(RecordingClient.calls) == 2


def test_plugin_balance_disabled_and_unsupported(tmp_path, monkeypatch) -> None:
    _patch_client(monkeypatch, _deepseek_handler)
    openai = FakeProviderInstance(
        {
            "id": "openai/gpt",
            "provider": "openai",
            "type": "openai_chat_completion",
            "api_base": "https://api.openai.com/v1",
            "model": "gpt",
            "enable": True,
            "key": ["sk-openai-123456"],
        }
    )
    ctx = FakeContext(providers=[_deepseek_instance(), openai])
    p = make_plugin(tmp_path, monkeypatch, ctx, {"balance_enable": False})
    payload = asyncio.run(p._refresh_balance(force=True))
    assert payload["enabled"] is False
    assert payload["providers"] == []
    assert RecordingClient.calls == []

    # 启用后：不支持的厂商标记 supported=False
    p.config["balance_enable"] = True
    payload2 = asyncio.run(p._refresh_balance(force=True))
    by_id = {item["id"]: item for item in payload2["providers"]}
    assert by_id["openai/gpt"]["supported"] is False
    assert by_id["deepseek/deepseek-v4-flash"]["supported"] is True


def test_cmd_balance_outputs_text_and_handles_disabled(tmp_path, monkeypatch) -> None:
    _patch_client(monkeypatch, _deepseek_handler)
    ctx = FakeContext(providers=[_deepseek_instance()])
    p = make_plugin(tmp_path, monkeypatch, ctx)
    text = asyncio.run(_collect_cmd(p, FakeEvent()))
    assert "模型余额" in text
    assert "deepseek/deepseek-v4-flash" in text
    assert "¥110.00" in text
    assert "现金 ¥100.00" in text
    assert "赠金 ¥10.00" in text
    assert "更新时间" in text

    p.config["balance_enable"] = False
    RecordingClient.calls = []
    disabled = asyncio.run(_collect_cmd(p, FakeEvent()))
    assert "未启用" in disabled
    assert RecordingClient.calls == []

    p.config["balance_enable"] = True
    p.config["balance_custom"] = ["bad-entry"]
    RecordingClient.calls = []
    with_error = asyncio.run(_collect_cmd(p, FakeEvent()))
    assert "自定义余额源配置有误" in with_error


def test_cmd_balance_alias_and_handler_registered() -> None:
    assert QQWatchdogPlugin is not None  # 类导入即注册
    from astrbot_plugin_qq_watchdog.main import COMMAND_ALIASES

    assert COMMAND_ALIASES["wd_balance"] == {"看门狗余额"}


def test_low_balance_alert_and_cooldown(tmp_path, monkeypatch) -> None:
    sent: list[tuple] = []

    async def fake_send(event, title, body, target_label, **kwargs):  # noqa: ANN001, ARG002
        sent.append((event, title, body, target_label))

    state = {"total": "110.00"}

    def handler(url, headers):  # noqa: ARG001
        payload = {
            "is_available": True,
            "balance_infos": [
                {
                    "currency": "CNY",
                    "total_balance": state["total"],
                    "granted_balance": "0.00",
                    "topped_up_balance": state["total"],
                }
            ],
        }
        return FakeResponse(200, payload)

    _patch_client(monkeypatch, handler)
    ctx = FakeContext(providers=[_deepseek_instance()])
    p = make_plugin(tmp_path, monkeypatch, ctx, {"balance_alert_threshold": 200.0})
    p._send_rendered = fake_send  # type: ignore[method-assign]

    asyncio.run(p._refresh_balance(force=True))
    assert len(sent) == 1
    event, title, body, target_label = sent[0]
    assert event == "balance"
    assert "余额不足" in title
    assert target_label == "deepseek/deepseek-v4-flash"
    assert "¥110.00" in body and "¥200.00" in body

    # 冷却期内再次刷新不重复告警
    asyncio.run(p._refresh_balance(force=True))
    assert len(sent) == 1

    # 余额回升 → 清除告警标记；再次低于阈值时重新告警
    state["total"] = "500.00"
    asyncio.run(p._refresh_balance(force=True))
    assert len(sent) == 1
    state["total"] = "50.00"
    asyncio.run(p._refresh_balance(force=True))
    assert len(sent) == 2
    assert "¥50.00" in sent[1][2]


def test_low_balance_alert_skipped_when_threshold_zero(tmp_path, monkeypatch) -> None:
    sent: list[tuple] = []

    async def fake_send(*args, **kwargs):  # noqa: ANN002, ANN003
        sent.append((args, kwargs))

    _patch_client(monkeypatch, _deepseek_handler)
    ctx = FakeContext(providers=[_deepseek_instance()])
    p = make_plugin(tmp_path, monkeypatch, ctx)
    p._send_rendered = fake_send  # type: ignore[method-assign]
    asyncio.run(p._refresh_balance(force=True))
    assert sent == []


def test_config_check_reports_bad_balance_custom(tmp_path, monkeypatch) -> None:
    _patch_client(monkeypatch, _deepseek_handler)
    ctx = FakeContext(providers=[_deepseek_instance()])
    p = make_plugin(tmp_path, monkeypatch, ctx, {"balance_custom": ["bad-entry"]})
    issues = p._config_check_issues("zh-CN")
    assert any("自定义余额源配置有误" in item for item in issues)
