"""中文命令别名注册检查：每个 /wd_* 命令都注册了 /看门狗* 中文别名。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import astrbot_plugin_qq_watchdog.main  # noqa: E402, F401
from astrbot.core.star.filter.command import CommandFilter  # noqa: E402
from astrbot.core.star.star_handler import star_handlers_registry  # noqa: E402
from astrbot_plugin_qq_watchdog.main import COMMAND_ALIASES  # noqa: E402


def _registered_aliases() -> dict[str, set[str]]:
    """从 AstrBot 处理器注册表读回本插件每个命令的别名集合。"""
    found: dict[str, set[str]] = {}
    for handler in star_handlers_registry.star_handlers_map.values():
        if "astrbot_plugin_qq_watchdog" not in (handler.handler_module_path or ""):
            continue
        for flt in handler.event_filters:
            if isinstance(flt, CommandFilter):
                found[flt.command_name] = set(flt.alias)
    return found


def test_every_wd_command_registers_chinese_alias() -> None:
    """每个 /wd_* 命令都注册了对应的中文别名，且均为「看门狗」前缀。"""
    cmds = _registered_aliases()
    assert set(COMMAND_ALIASES) <= set(cmds), set(COMMAND_ALIASES) - set(cmds)
    for name, aliases in COMMAND_ALIASES.items():
        assert aliases, name
        assert cmds[name] == aliases
        for alias in aliases:
            assert alias.startswith("看门狗")
            assert any("\u4e00" <= ch <= "\u9fff" for ch in alias)


def test_alias_map_covers_all_wd_commands() -> None:
    """所有以 wd_ 开头注册的命令都在别名表里，没有遗漏。"""
    cmds = _registered_aliases()
    wd_names = {name for name in cmds if name.startswith("wd_")}
    assert wd_names == set(COMMAND_ALIASES)
