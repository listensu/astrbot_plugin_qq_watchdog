"""v1.2.0 官方规范整改的回归测试。

覆盖：get_data_dir 使用 self.name、官方 KV 绑定存储与旧 state.json 迁移、
unique_session 变化检测、get_locale 传入 UMO、i18n/metadata/logo 合规。
"""

from __future__ import annotations

import asyncio
import json
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from astrbot.api.star import StarTools  # noqa: E402
from astrbot_plugin_qq_watchdog.main import PLUGIN_NAME, QQWatchdogPlugin  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


class FakeContext:
    def __init__(self, unique_session: bool | None = None) -> None:
        self._unique_session = unique_session

    async def get_locale(self, umo=None) -> str:  # noqa: ARG002
        return "zh-CN"

    def get_platform_inst(self, platform_id):  # noqa: ARG002
        return None

    def get_config(self, umo=None):  # noqa: ARG002
        if self._unique_session is None:
            return None
        return {"platform_settings": {"unique_session": self._unique_session}}


class FakeConfig(dict):
    def save_config(self) -> None:
        self["_saved"] = True


def make_plugin(cfg: dict | None = None, ctx: FakeContext | None = None):
    return QQWatchdogPlugin(ctx or FakeContext(), config=FakeConfig(cfg or {}))


# --- A3 / 数据目录 ---------------------------------------------------


def test_data_dir_uses_injected_self_name(tmp_path, monkeypatch) -> None:
    """框架注入 self.name 时，get_data_dir 参数应为该值，而非硬编码字符串。"""
    seen: list[str] = []

    def fake(cls, plugin_name=None):  # noqa: ANN001, ARG001
        seen.append(plugin_name)
        return tmp_path

    monkeypatch.setattr(StarTools, "get_data_dir", classmethod(fake))
    monkeypatch.setattr(
        QQWatchdogPlugin, "name", "astrbot_plugin_custom", raising=False
    )
    make_plugin()
    assert seen == ["astrbot_plugin_custom"]


def test_data_dir_falls_back_to_module_constant(tmp_path, monkeypatch) -> None:
    """独立实例化无 self.name 注入时，仍走同一 API（常量兜底），不回退本地目录。"""
    seen: list[str] = []

    def fake(cls, plugin_name=None):  # noqa: ANN001, ARG001
        seen.append(plugin_name)
        return tmp_path

    monkeypatch.setattr(StarTools, "get_data_dir", classmethod(fake))
    monkeypatch.delattr(QQWatchdogPlugin, "name", raising=False)
    p = make_plugin()
    assert seen == [PLUGIN_NAME]
    assert p.store.data_dir == tmp_path


# --- A2 / B1 会话绑定 -------------------------------------------------


def test_kv_bindings_load_and_meta(tmp_path, monkeypatch) -> None:
    """从官方 KV 载入绑定记录（含 unique_session 快照）。"""
    records = {
        "webchat": {
            "umo": "webchat:FriendMessage:u1",
            "unique_session": False,
            "ts": 1.0,
        }
    }
    monkeypatch.setattr(
        StarTools, "get_data_dir", classmethod(lambda cls, n=None: tmp_path)
    )

    async def fake_get(self, key, default=None):  # noqa: ANN001, ARG001
        return records if key == "watchdog.bindings" else default

    monkeypatch.setattr(QQWatchdogPlugin, "get_kv_data", fake_get)
    p = make_plugin()
    asyncio.run(p._load_bindings())
    assert p._bindings["webchat"] == "webchat:FriendMessage:u1"
    assert p._binding_meta["webchat"]["unique_session"] is False


def test_kv_bindings_migrate_legacy_state(tmp_path, monkeypatch) -> None:
    """旧 state.json 绑定一次性迁移到 KV，并补 unique_session 快照。"""
    monkeypatch.setattr(
        StarTools, "get_data_dir", classmethod(lambda cls, n=None: tmp_path)
    )
    p = make_plugin(ctx=FakeContext(unique_session=True))
    p.store.set_binding("webchat", "webchat:FriendMessage:legacy")
    saved: list[dict] = []

    async def fake_get(self, key, default=None):  # noqa: ANN001, ARG001
        return None

    async def fake_put(self, key, value):  # noqa: ANN001, ARG001
        saved.append(value)

    monkeypatch.setattr(QQWatchdogPlugin, "get_kv_data", fake_get)
    monkeypatch.setattr(QQWatchdogPlugin, "put_kv_data", fake_put)
    asyncio.run(p._load_bindings())
    assert p._bindings["webchat"] == "webchat:FriendMessage:legacy"
    assert saved and saved[0]["webchat"]["umo"].endswith("legacy")
    assert saved[0]["webchat"]["unique_session"] is True


def test_unique_session_change_is_warned(tmp_path, monkeypatch) -> None:
    """隔离对话开关变化时应提示重新 /wd_bind。"""
    monkeypatch.setattr(
        StarTools, "get_data_dir", classmethod(lambda cls, n=None: tmp_path)
    )
    p = make_plugin(ctx=FakeContext(unique_session=True))
    p._binding_meta["webchat"] = {"unique_session": False}
    warnings: list[str] = []
    p.logger = type(
        "L", (), {"warning": lambda self, *a: warnings.append(a[0] % a[1:])}
    )()  # type: ignore[assignment]
    p._warn_if_session_binding_stale("webchat", "webchat:FriendMessage:u1")
    assert warnings and "unique_session" in warnings[0] and "/wd_bind" in warnings[0]


def test_unique_session_reads_session_config(tmp_path, monkeypatch) -> None:
    """_unique_session_enabled 读取会话实际生效配置，缺失时安全返回 None。"""
    monkeypatch.setattr(
        StarTools, "get_data_dir", classmethod(lambda cls, n=None: tmp_path)
    )
    p = make_plugin(ctx=FakeContext(unique_session=True))
    assert p._unique_session_enabled("umo") is True
    assert make_plugin(ctx=FakeContext())._unique_session_enabled("umo") is None


# --- B7 / 语言查询 ---------------------------------------------------


def test_render_alert_passes_umo_to_get_locale(tmp_path, monkeypatch) -> None:
    """告警渲染按官方 i18n 规范把 UMO 传给 get_locale。"""
    monkeypatch.setattr(
        StarTools, "get_data_dir", classmethod(lambda cls, n=None: tmp_path)
    )
    seen: list = []

    class Ctx(FakeContext):
        async def get_locale(self, umo=None):
            seen.append(umo)
            return "zh-CN"

    p = make_plugin(ctx=Ctx())
    asyncio.run(p._render_alert("test", umo="webchat:FriendMessage:u1"))
    assert seen == ["webchat:FriendMessage:u1"]


# --- B2 / B4 / B8 静态资源合规 ---------------------------------------


def test_i18n_files_match_schema() -> None:
    """官方 i18n 目录存在、嵌套结构、覆盖全部配置项与 metadata。"""
    schema = json.loads((ROOT / "_conf_schema.json").read_text(encoding="utf-8"))
    for loc in ("zh-CN", "en-US"):
        data = json.loads(
            (ROOT / ".astrbot-plugin" / "i18n" / f"{loc}.json").read_text(
                encoding="utf-8"
            )
        )
        assert isinstance(data, dict)
        assert set(data["metadata"]) >= {"display_name", "short_desc", "desc"}
        assert set(data["config"]) == set(schema), loc
        for key, item in schema.items():
            assert "description" in data["config"][key], (loc, key)
            if "hint" in item:
                assert "hint" in data["config"][key], (loc, key)
        # 不支持点号扁平 key
        assert not any("." in k for k in data["config"])


def test_metadata_platform_ids_and_version() -> None:
    """support_platforms 全部为官方适配器 ID；version 不带 v 前缀。"""
    import yaml

    from astrbot.core.star.filter.platform_adapter_type import ADAPTER_NAME_2_TYPE

    meta = yaml.safe_load((ROOT / "metadata.yaml").read_text(encoding="utf-8"))
    assert set(meta["support_platforms"]) <= set(ADAPTER_NAME_2_TYPE)
    assert not meta["version"].startswith("v")
    assert not meta["astrbot_version"].startswith("v")


def test_logo_is_256_square_png() -> None:
    """logo.png 为 1:1、256x256 的 PNG。"""
    raw = (ROOT / "logo.png").read_bytes()
    assert raw.startswith(b"\x89PNG\r\n\x1a\n")
    w, h = struct.unpack(">II", raw[16:24])
    assert (w, h) == (256, 256)
