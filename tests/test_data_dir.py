"""数据目录测试：状态持久化始终落在 StarTools.get_data_dir 返回的插件数据目录。

历史上存在"异常时回退到 Path(__file__).parent/'_data'"的兜底，会把状态
写进插件自身目录，升级/重装时易丢失且难以审计。这里锁定唯一数据源行为，
防止回归。
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from astrbot.api.star import StarTools  # noqa: E402
from astrbot_plugin_qq_watchdog.main import QQWatchdogPlugin  # noqa: E402

PLUGIN_DIR = Path(__file__).resolve().parents[1]


class FakeContext:
    async def get_locale(self, umo=None) -> str:  # noqa: ARG002
        return "zh-CN"

    def get_platform_inst(self, platform_id):  # noqa: ARG002
        return None


class FakeConfig(dict):
    def save_config(self) -> None:
        self["_saved"] = True


def test_store_uses_framework_data_dir(tmp_path, monkeypatch) -> None:
    """状态目录 == StarTools.get_data_dir 返回值，且落盘发生在该目录。"""
    expected = tmp_path / "plugin_data" / "astrbot_plugin_qq_watchdog"

    def fake_get_data_dir(cls, plugin_name=None):  # noqa: ANN001, ARG001
        expected.mkdir(parents=True, exist_ok=True)
        return expected

    monkeypatch.setattr(StarTools, "get_data_dir", classmethod(fake_get_data_dir))

    p = QQWatchdogPlugin(FakeContext(), config=FakeConfig({}))
    assert p.store.data_dir == expected
    assert p.store.path == expected / "state.json"
    assert not str(p.store.data_dir).startswith(str(PLUGIN_DIR)), (
        "状态不应写入插件自身目录"
    )

    p.store.set_state({"state": "ONLINE"})
    assert (expected / "state.json").exists()
    assert not (PLUGIN_DIR / "_data").exists()


def test_get_data_dir_failure_is_not_silently_fallen_back(monkeypatch) -> None:
    """框架数据目录不可用时不再静默降级到本地目录，而是显式失败。"""

    def broken(cls, plugin_name=None):  # noqa: ANN001, ARG001
        raise RuntimeError("Unable to create directory: permission denied")

    monkeypatch.setattr(StarTools, "get_data_dir", classmethod(broken))

    with pytest.raises(RuntimeError, match="permission denied"):
        QQWatchdogPlugin(FakeContext(), config=FakeConfig({}))
    assert not (PLUGIN_DIR / "_data").exists()
