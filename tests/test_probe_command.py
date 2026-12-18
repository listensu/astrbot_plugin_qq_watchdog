"""即时探测命令 /wd_probe 的单元测试（纯诊断、不推进状态机）。"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from astrbot_plugin_qq_watchdog.i18n import probe_method_label  # noqa: E402
from astrbot_plugin_qq_watchdog.main import QQWatchdogPlugin  # noqa: E402
from astrbot_plugin_qq_watchdog.probe import ProbeResult  # noqa: E402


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

    def plain_result(self, text: str) -> str:
        return text


class FakeProbe:
    def __init__(
        self,
        result: ProbeResult | None = None,
        raises: Exception | None = None,
    ) -> None:
        self.result = result
        self.raises = raises
        self.calls = 0

    async def probe(self) -> ProbeResult:
        self.calls += 1
        if self.raises:
            raise self.raises
        assert self.result is not None
        return self.result


def make_plugin() -> QQWatchdogPlugin:
    return QQWatchdogPlugin(FakeContext(), config=FakeConfig({}))


def collect(
    plugin: QQWatchdogPlugin,
    result: ProbeResult | None = None,
    raises: Exception | None = None,
) -> tuple[list[str], FakeProbe]:
    """执行 cmd_probe 并收集全部回复文本。"""
    fake = FakeProbe(result, raises)
    plugin.probe = fake  # type: ignore[assignment]
    plugin._check_admin = lambda e: True  # type: ignore[method-assign] # noqa: ARG005

    async def run() -> list[str]:
        return [msg async for msg in plugin.cmd_probe(FakeEvent())]

    return asyncio.run(run()), fake


def test_probe_ok_output_and_no_state_change() -> None:
    """在线：输出方式与状态，且不改变状态机快照。"""
    plugin = make_plugin()
    before = plugin.sm.snapshot.to_dict()
    msgs, fake = collect(plugin, ProbeResult(ok=True, method="instance", reason=""))
    assert len(msgs) == 1 and fake.calls == 1
    text = msgs[0]
    assert "即时探测" in text and "在线" in text
    assert "平台实例 get_status" in text
    assert "当前状态：ONLINE" in text
    assert "本次仅诊断" in text
    assert plugin.sm.snapshot.to_dict() == before


def test_probe_fail_output() -> None:
    """离线：显示可读方式与原始失败原因。"""
    plugin = make_plugin()
    before = plugin.sm.snapshot.to_dict()
    msgs, fake = collect(
        plugin, ProbeResult(ok=False, method="none", reason="all methods failed")
    )
    text = msgs[0]
    assert "离线" in text and "无可用判定方式" in text
    assert "all methods failed" in text
    assert fake.calls == 1
    assert plugin.sm.snapshot.to_dict() == before


def test_probe_exception_is_reported() -> None:
    """探测本身抛异常时命令不崩，给出可读原因。"""
    plugin = make_plugin()
    msgs, _ = collect(plugin, raises=RuntimeError("boom"))
    assert "RuntimeError: boom" in msgs[0]
    assert "离线" in msgs[0]


def test_probe_admin_only() -> None:
    """非管理员不执行探测。"""
    plugin = make_plugin()
    plugin._check_admin = lambda e: False  # type: ignore[method-assign]
    fake = FakeProbe(ProbeResult(ok=True, method="instance"))
    plugin.probe = fake  # type: ignore[assignment]

    async def run() -> list[str]:
        return [msg async for msg in plugin.cmd_probe(FakeEvent())]

    assert asyncio.run(run()) == ["该命令仅管理员可用。"]
    assert fake.calls == 0


def test_probe_method_label() -> None:
    assert probe_method_label("heartbeat") == "心跳兜底"
    assert probe_method_label("http", "en-US") == "HTTP /get_status"
    assert probe_method_label("unknown") == "unknown"
