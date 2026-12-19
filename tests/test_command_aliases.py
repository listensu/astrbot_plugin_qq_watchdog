"""中文命令别名注册检查：每个 /wd_* 都注册了 /QQ* 中文别名（避免裸短名冲突）。"""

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


def test_every_wd_command_registers_qq_prefixed_chinese_alias() -> None:
    """每个 /wd_* 都有且只有一个 /QQ* 中文别名；不再使用裸短名或「看门狗」前缀。"""
    cmds = _registered_aliases()
    assert set(COMMAND_ALIASES) <= set(cmds), set(COMMAND_ALIASES) - set(cmds)
    for name, aliases in COMMAND_ALIASES.items():
        assert cmds[name] == aliases, name
        assert len(aliases) == 1, (name, aliases)
        alias = next(iter(aliases))
        assert alias.startswith("QQ"), alias
        assert any("\u4e00" <= ch <= "\u9fff" for ch in alias)
    assert cmds["wd_status"] == {"QQ状态"}
    assert cmds["wd_help"] == {"QQ帮助"}


def test_alias_map_covers_all_wd_commands() -> None:
    """所有以 wd_ 开头注册的命令都在别名表里，没有遗漏。"""
    cmds = _registered_aliases()
    wd_names = {name for name in cmds if name.startswith("wd_")}
    assert wd_names == set(COMMAND_ALIASES)
