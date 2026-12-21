"""共享测试夹具：默认桩掉外网连通性探测，避免单测访问真实网络。"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_PARENT = Path(__file__).resolve().parents[2]
if str(_PARENT) not in sys.path:
    sys.path.insert(0, str(_PARENT))


@pytest.fixture(autouse=True)
def _stub_external_connectivity(monkeypatch):
    """所有用例默认把外网连通性探测桩为「未判定」；归因用例自行覆盖。"""
    from astrbot_plugin_qq_watchdog import probe as probe_mod

    async def _fake(urls, timeout=3.0):  # noqa: ARG001
        return probe_mod.ConnectivityResult(reachable=None, reason="test stub")

    monkeypatch.setattr(probe_mod, "check_external_connectivity", _fake)
