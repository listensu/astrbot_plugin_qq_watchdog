"""输入值 MD5 指纹存放与 /wd_code 校验命令的回归测试。

覆盖：只存 32 位摘要、绝不落盘/回显原值；官方 KV 优先与 state.json 回退；
配置授权码自动同步为指纹；/wd_code 首次存放、匹配/不匹配、管理员限制；
/wd_status 只显示指纹短前缀。
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from astrbot.api.star import StarTools  # noqa: E402
from astrbot_plugin_qq_watchdog.main import (  # noqa: E402
    _KV_SECRET_FP_KEY,
    QQWatchdogPlugin,
    md5_fingerprint,
)
from astrbot_plugin_qq_watchdog.store import WatchStore  # noqa: E402

RAW = "authcode-123456"
MD5_RAW = md5_fingerprint(RAW)


class FakeContext:
    async def get_locale(self, umo=None) -> str:  # noqa: ARG002
        return "zh-CN"

    def get_platform_inst(self, platform_id):  # noqa: ARG002
        return None


class FakeConfig(dict):
    def save_config(self) -> None:
        self["_saved"] = True


class FakeEvent:
    unified_msg_origin = "webchat:FriendMessage:tester"

    def is_admin(self) -> bool:
        return True

    def plain_result(self, text: str) -> str:
        return text


def make_plugin(tmp_path, monkeypatch, cfg: dict | None = None) -> QQWatchdogPlugin:
    monkeypatch.setattr(
        StarTools, "get_data_dir", classmethod(lambda cls, n=None: tmp_path)
    )
    return QQWatchdogPlugin(FakeContext(), config=FakeConfig(cfg or {}))


def collect(plugin: QQWatchdogPlugin, value: str = "") -> list[str]:
    async def run() -> list[str]:
        return [msg async for msg in plugin.cmd_code(FakeEvent(), value)]

    return asyncio.run(run())


# --- 摘要本身 ---------------------------------------------------------


def test_md5_fingerprint_known_value_and_normalization() -> None:
    assert md5_fingerprint("123456") == "e10adc3949ba59abbe56e057f20f883e"
    assert md5_fingerprint(" 123456 ") == md5_fingerprint("123456")
    assert md5_fingerprint("") == ""
    assert md5_fingerprint("   ") == ""
    assert len(MD5_RAW) == 32 and MD5_RAW.isalnum()


def test_store_only_writes_digest(tmp_path) -> None:
    """state.json 里只有摘要，不出现用户输入原值。"""
    store = WatchStore(tmp_path)
    assert store.get_secret_fingerprint() == ""
    store.set_secret_fingerprint(MD5_RAW)
    assert store.get_secret_fingerprint() == MD5_RAW
    raw_text = (tmp_path / "state.json").read_text(encoding="utf-8")
    assert MD5_RAW in raw_text and RAW not in raw_text
    assert json.loads(raw_text)["secret_fingerprint"] == MD5_RAW


# --- 载入 / 同步 ------------------------------------------------------


def test_load_syncs_config_secret_to_kv(tmp_path, monkeypatch) -> None:
    """配置里的授权码被算成 MD5 存入 KV，写入值不含原值。"""
    p = make_plugin(tmp_path, monkeypatch, {"email_password": RAW})
    written: list[tuple[str, object]] = []

    async def fake_get(self, key, default=None):  # noqa: ANN001, ARG001
        return None

    async def fake_put(self, key, value):  # noqa: ANN001, ARG001
        written.append((key, value))

    monkeypatch.setattr(QQWatchdogPlugin, "get_kv_data", fake_get)
    monkeypatch.setattr(QQWatchdogPlugin, "put_kv_data", fake_put)
    asyncio.run(p._load_secret_fingerprint())
    assert p._secret_fp == MD5_RAW
    assert written == [(_KV_SECRET_FP_KEY, MD5_RAW)]
    assert RAW not in str(written)


def test_load_prefers_existing_kv_and_refreshes_on_change(
    tmp_path, monkeypatch
) -> None:
    """配置授权码变化时指纹跟着更新；KV 已是新值时不再重复写。"""
    p = make_plugin(tmp_path, monkeypatch, {"email_password": RAW})
    writes: list[str] = []

    async def fake_get(self, key, default=None):  # noqa: ANN001, ARG001
        return md5_fingerprint("old-secret")

    async def fake_put(self, key, value):  # noqa: ANN001, ARG001
        writes.append(str(value))

    monkeypatch.setattr(QQWatchdogPlugin, "get_kv_data", fake_get)
    monkeypatch.setattr(QQWatchdogPlugin, "put_kv_data", fake_put)
    asyncio.run(p._load_secret_fingerprint())
    assert p._secret_fp == MD5_RAW
    assert writes == [MD5_RAW]


def test_load_keeps_stored_when_config_empty(tmp_path, monkeypatch) -> None:
    """配置里授权码为空时保留已存指纹，不清空也不写盘。"""
    p = make_plugin(tmp_path, monkeypatch, {"email_password": ""})
    writes: list[str] = []

    async def fake_get(self, key, default=None):  # noqa: ANN001, ARG001
        return MD5_RAW

    async def fake_put(self, key, value):  # noqa: ANN001, ARG001
        writes.append(str(value))

    monkeypatch.setattr(QQWatchdogPlugin, "get_kv_data", fake_get)
    monkeypatch.setattr(QQWatchdogPlugin, "put_kv_data", fake_put)
    asyncio.run(p._load_secret_fingerprint())
    assert p._secret_fp == MD5_RAW and not writes


def test_load_falls_back_to_state_json(tmp_path, monkeypatch) -> None:
    """KV 不可用时从 state.json 读，KV 写失败时也回退文件存储。"""
    p = make_plugin(tmp_path, monkeypatch, {"email_password": ""})
    p.store.set_secret_fingerprint(MD5_RAW)

    async def fake_get(self, key, default=None):  # noqa: ANN001, ARG001
        return None

    async def bad_put(self, key, value):  # noqa: ANN001, ARG001
        raise RuntimeError("kv down")

    monkeypatch.setattr(QQWatchdogPlugin, "get_kv_data", fake_get)
    monkeypatch.setattr(QQWatchdogPlugin, "put_kv_data", bad_put)
    asyncio.run(p._load_secret_fingerprint())
    assert p._secret_fp == MD5_RAW
    p._secret_fp = md5_fingerprint("another")
    asyncio.run(p._save_secret_fingerprint())
    assert p.store.get_secret_fingerprint() == md5_fingerprint("another")


# --- /wd_code ---------------------------------------------------------


def test_wd_code_stores_digest_on_first_use(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    saved: list[str] = []

    async def fake_put(self, key, value):  # noqa: ANN001, ARG001
        saved.append(str(value))

    monkeypatch.setattr(QQWatchdogPlugin, "put_kv_data", fake_put)
    msgs = collect(p, RAW)
    assert len(msgs) == 1 and "已按 MD5 存放指纹" in msgs[0]
    assert RAW not in msgs[0]
    assert p._secret_fp == MD5_RAW and saved == [MD5_RAW]


def test_wd_code_match_and_mismatch_never_echo_input(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    p._secret_fp = MD5_RAW
    ok = collect(p, RAW)
    bad = collect(p, "wrong-value")
    assert "匹配" in ok[0] and "不匹配" in bad[0]
    assert RAW not in ok[0] and "wrong-value" not in bad[0]
    assert MD5_RAW[:8] in ok[0] and MD5_RAW[:8] in bad[0]
    assert md5_fingerprint("wrong-value")[:8] in bad[0]


def test_wd_code_usage_and_admin_only(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch, {"admins_only": True})
    assert "用法" in collect(p, "")[0]
    p._check_admin = lambda e: False  # type: ignore[method-assign] # noqa: ARG005
    assert collect(p, RAW) == ["该命令仅管理员可用。"]
    assert p._secret_fp == ""


# --- /wd_status --------------------------------------------------------


def test_wd_status_shows_short_fingerprint_only(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch, {"email_password": RAW})
    p._secret_fp = MD5_RAW
    p._check_admin = lambda e: True  # type: ignore[method-assign] # noqa: ARG005

    async def run() -> list[str]:
        return [msg async for msg in p.cmd_status(FakeEvent())]

    text = asyncio.run(run())[0]
    assert "授权码指纹：" in text and MD5_RAW[:8] in text
    assert MD5_RAW not in text and RAW not in text
