"""中文命令别名注册检查：每个 /wd_* 都注册了 /看门狗* 中文别名（避免裸短名冲突）。"""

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


def test_every_wd_command_registers_watchdog_prefixed_chinese_alias() -> None:
    """每个 /wd_* 都有且只有一个 /看门狗* 中文别名（避免裸短名与其他插件冲突）。"""
    cmds = _registered_aliases()
    assert set(COMMAND_ALIASES) <= set(cmds), set(COMMAND_ALIASES) - set(cmds)
    for name, aliases in COMMAND_ALIASES.items():
        assert cmds[name] == aliases, name
        assert len(aliases) == 1, (name, aliases)
        alias = next(iter(aliases))
        if name == "wd_usage":
            # 用量命令按用户要求使用 /词元用量（不带看门狗前缀）
            assert alias == "词元用量"
        else:
            assert alias.startswith("看门狗"), alias
        assert any("\u4e00" <= ch <= "\u9fff" for ch in alias)
    assert cmds["wd_status"] == {"看门狗状态"}
    assert cmds["wd_help"] == {"看门狗帮助"}


def test_alias_map_covers_all_wd_commands() -> None:
    """所有以 wd_ 开头注册的命令都在别名表里，没有遗漏。"""
    cmds = _registered_aliases()
    wd_names = {name for name in cmds if name.startswith("wd_")}
    assert wd_names == set(COMMAND_ALIASES)


def test_handlers_bind_to_star_map_entry() -> None:
    """处理器的 handler_module_path 必须能命中 star_map（框架按此绑定实例）。

    装饰器方法定义在别的模块（例如误移进 mixin）时 handler.__module__ 会变，
    star_map.get() 拿不到插件 → 运行时命令静默失效。本测试防该回归。
    """
    from astrbot.core.star.star import star_map
    from astrbot.core.star.star_handler import star_handlers_registry

    from astrbot_plugin_qq_watchdog.main import QQWatchdogPlugin

    bound = 0
    for handler in star_handlers_registry.star_handlers_map.values():
        if "astrbot_plugin_qq_watchdog" not in (handler.handler_module_path or ""):
            continue
        plugin = star_map.get(handler.handler_module_path)
        assert plugin is not None, handler.handler_module_path
        assert plugin.star_cls_type is QQWatchdogPlugin
        bound += 1
    assert bound >= len(COMMAND_ALIASES)  # 至少覆盖全部命令（+按钮/消息钩子）
