"""中文命令别名注册检查：每个 /wd_* 都注册了简短中文名，并保留 /看门狗* 兼容别名。"""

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


def test_every_wd_command_registers_short_and_compat_chinese_alias() -> None:
    """每个 /wd_* 都有简短中文名（不带「看门狗」），且保留旧 /看门狗* 兼容别名。"""
    cmds = _registered_aliases()
    assert set(COMMAND_ALIASES) <= set(cmds), set(COMMAND_ALIASES) - set(cmds)
    for name, aliases in COMMAND_ALIASES.items():
        assert cmds[name] == aliases, name
        short = {a for a in aliases if not a.startswith("看门狗")}
        compat = {a for a in aliases if a.startswith("看门狗")}
        assert len(short) == 1, (name, aliases)
        short_name = next(iter(short))
        assert compat == {"看门狗" + short_name}, (name, aliases)
        for alias in aliases:
            assert any("\u4e00" <= ch <= "\u9fff" for ch in alias)
    assert "状态" in cmds["wd_status"] and "看门狗状态" in cmds["wd_status"]
    assert "帮助" in cmds["wd_help"] and "看门狗帮助" in cmds["wd_help"]


def test_alias_map_covers_all_wd_commands() -> None:
    """所有以 wd_ 开头注册的命令都在别名表里，没有遗漏。"""
    cmds = _registered_aliases()
    wd_names = {name for name in cmds if name.startswith("wd_")}
    assert wd_names == set(COMMAND_ALIASES)
