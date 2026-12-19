"""平台实例 ID 解析测试：修复"端在线却误判下线"的根因。

AstrBot v4.30.5 多机器人体系下，平台实例的 meta.id 是配置里的唯一 ID
（如「绘梨衣」），meta.name 才是适配器类型（aiocqhttp）。watch_target 填
类型名时必须自动解析到实例 ID，否则 get_platform_inst 与消息心跳都会失配。
"""

from __future__ import annotations

import asyncio
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from astrbot_plugin_qq_watchdog.main import QQWatchdogPlugin  # noqa: E402


class FakeMeta:
    def __init__(self, pid: str, name: str) -> None:
        self.id = pid
        self.name = name


class FakeInst:
    def __init__(self, pid: str, name: str) -> None:
        self._meta = FakeMeta(pid, name)

    def meta(self) -> FakeMeta:
        return self._meta


class FakePM:
    def __init__(self, insts: list[FakeInst]) -> None:
        self.platform_insts = insts


class FakeContext:
    def __init__(self, insts: list[FakeInst] | None = None) -> None:
        self.platform_manager = FakePM(insts or [])

    async def get_locale(self, umo=None) -> str:  # noqa: ARG002
        return "zh-CN"

    def get_platform_inst(self, platform_id):  # noqa: ARG002
        for inst in self.platform_manager.platform_insts:
            if inst.meta().id == platform_id:
                return inst
        return None


class FakeConfig(dict):
    def save_config(self) -> None:
        self["_saved"] = True


class FakeEvent:
    def __init__(self, platform_id: str) -> None:
        self.unified_msg_origin = f"{platform_id}:FriendMessage:tester"
        self._platform_id = platform_id

    def get_platform_id(self) -> str:
        return self._platform_id

    def plain_result(self, text: str) -> str:
        return text


def make_plugin(cfg: dict, insts: list[FakeInst] | None = None) -> QQWatchdogPlugin:
    return QQWatchdogPlugin(FakeContext(insts), config=FakeConfig(cfg))


def test_type_name_resolves_to_instance_id() -> None:
    """watch_target 填适配器类型名时，自动选中该类型第一个实例。"""
    p = make_plugin({"watch_target": "aiocqhttp"}, [FakeInst("绘梨衣", "aiocqhttp")])
    assert p._resolve_platform_id() == "绘梨衣"
    assert p.probe.platform_id == "绘梨衣"


def test_exact_instance_id_wins() -> None:
    """精确填实例 ID 时直接命中。"""
    p = make_plugin(
        {"watch_target": "绘梨衣"},
        [FakeInst("绘梨衣", "aiocqhttp"), FakeInst("绘梨衣微信", "weixin_oc")],
    )
    assert p._resolve_platform_id() == "绘梨衣"


def test_no_instances_falls_back_to_raw_value() -> None:
    """平台尚未加载完成时安全回退原值，不抛异常。"""
    p = make_plugin({"watch_target": "aiocqhttp"})
    assert p._resolve_platform_id() == "aiocqhttp"


def test_unknown_target_is_kept_and_does_not_crash() -> None:
    """未匹配到任何实例时保留原值（由 WARNING 提示），不崩溃。"""
    p = make_plugin({"watch_target": "nope"}, [FakeInst("绘梨衣", "aiocqhttp")])
    assert p._resolve_platform_id() == "nope"


def test_heartbeat_matches_resolved_instance_id() -> None:
    """心跳只记录解析后实例 ID 的消息，类型名不再失配。"""
    p = make_plugin({"watch_target": "aiocqhttp"}, [FakeInst("绘梨衣", "aiocqhttp")])
    assert p.probe.last_message_ts == 0.0
    asyncio.run(p.on_any_message(FakeEvent("绘梨衣")))
    assert p.probe.last_message_ts > 0.0

    p2 = make_plugin({"watch_target": "aiocqhttp"}, [FakeInst("绘梨衣", "aiocqhttp")])
    asyncio.run(p2.on_any_message(FakeEvent("someone_else")))
    assert p2.probe.last_message_ts == 0.0


def test_probe_command_reports_resolved_id() -> None:
    """/wd_probe 显示的被监控端是解析后的实际实例 ID。"""
    p = make_plugin({"watch_target": "aiocqhttp"}, [FakeInst("绘梨衣", "aiocqhttp")])
    p._check_admin = lambda e: True  # type: ignore[method-assign]

    async def fake_probe():
        from astrbot_plugin_qq_watchdog.probe import ProbeResult

        return ProbeResult(ok=True, method="instance", reason="")

    class Holder:
        platform_id = ""

        async def probe(self):
            return await fake_probe()

    p.probe = Holder()  # type: ignore[assignment]

    async def run():
        return [msg async for msg in p.cmd_probe(FakeEvent("绘梨衣"))]

    text = asyncio.run(run())[0]
    assert "绘梨衣" in text


def test_resolve_info_logs_once_until_changed(caplog) -> None:
    """解析结果不变时只提示一次，避免每轮探活/每条消息刷屏。"""
    with caplog.at_level(logging.INFO):
        p = make_plugin(
            {"watch_target": "aiocqhttp"},
            [FakeInst("绘梨衣", "aiocqhttp")],
        )
        for _ in range(3):
            assert p._resolve_platform_id() == "绘梨衣"

    resolved = [
        r.getMessage() for r in caplog.records if "已解析到平台实例" in r.getMessage()
    ]
    assert len(resolved) == 1
    assert "绘梨衣" in resolved[0]

    # 平台实例变化（换实例/改名）后解析结果变化，应重新提示一次。
    p.context.platform_manager.platform_insts = [FakeInst("新实例", "aiocqhttp")]
    with caplog.at_level(logging.INFO):
        assert p._resolve_platform_id() == "新实例"

    resolved = [
        r.getMessage() for r in caplog.records if "已解析到平台实例" in r.getMessage()
    ]
    assert len(resolved) == 2
    assert "新实例" in resolved[-1]
