"""v1.4.0 新增能力测试：维护窗口、断网归因、周报、Webhook 模板/签名、看板趋势。"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from astrbot.api.star import StarTools  # noqa: E402
from astrbot_plugin_qq_watchdog import probe as probe_mod  # noqa: E402
from astrbot_plugin_qq_watchdog.main import QQWatchdogPlugin, _day_key  # noqa: E402
from astrbot_plugin_qq_watchdog.notifiers import webhook as webhook_mod  # noqa: E402
from astrbot_plugin_qq_watchdog.notifiers.webhook import (  # noqa: E402
    WebhookNotifier,
)
from astrbot_plugin_qq_watchdog.probe import (  # noqa: E402
    ConnectivityResult,
    ProbeResult,
    check_external_connectivity as _real_check_connectivity,
)
from astrbot_plugin_qq_watchdog.sysinfo import (  # noqa: E402
    HISTORY_MAX_POINTS,
    SystemSampler,
)
from astrbot_plugin_qq_watchdog.utils import (  # noqa: E402
    _maintenance_config_error,
    _maintenance_state,
    _parse_maintenance_windows,
)


class FakeMeta:
    def __init__(self, pid: str, name: str) -> None:
        self.id = pid
        self.name = name


class FakeInst:
    def __init__(self, pid: str = "绘梨衣", name: str = "aiocqhttp") -> None:
        self._meta = FakeMeta(pid, name)

    def meta(self) -> FakeMeta:
        return self._meta

    def get_client(self):
        return self


class FakeContext:
    def __init__(self, insts: list | None = None) -> None:
        self.platform_manager = type(
            "PM", (), {"platform_insts": insts or [FakeInst()]}
        )()
        self.registered_web_apis: list = []

    async def get_locale(self, umo=None) -> str:  # noqa: ARG002
        return "zh-CN"

    def get_platform_inst(self, platform_id):  # noqa: ARG002
        return None

    def register_web_api(self, route, handler, methods, desc) -> None:
        self.registered_web_apis.append((route, handler, methods, desc))


class FakeConfig(dict):
    def save_config(self) -> None:
        self["_saved"] = True


class FakeEvent:
    unified_msg_origin = "webchat:FriendMessage:tester"

    def is_admin(self) -> bool:
        return True

    def plain_result(self, text: str) -> str:
        return text


class FakeProbe:
    def __init__(self, ok: bool = True, reason: str = "") -> None:
        self.platform_id = ""
        self.ok = ok
        self.reason = reason

    async def probe(self) -> ProbeResult:
        return ProbeResult(ok=self.ok, method="instance", reason=self.reason)


def make_plugin(tmp_path, monkeypatch, cfg: dict | None = None) -> QQWatchdogPlugin:
    monkeypatch.setattr(
        StarTools, "get_data_dir", classmethod(lambda cls, n=None: tmp_path)
    )
    return QQWatchdogPlugin(FakeContext(), config=FakeConfig(cfg or {}))


def capture_alerts(monkeypatch, p: QQWatchdogPlugin) -> list[tuple]:
    sent: list[tuple] = []

    async def fake_send(event, title, body, target_label, **kwargs):  # noqa: ARG001
        sent.append((event, title, body, target_label))

    monkeypatch.setattr(p, "_send_rendered", fake_send)
    return sent


# ----------------------------------------------------------------------
# ① 计划维护窗口（定时静默）
# ----------------------------------------------------------------------


def test_parse_maintenance_windows_formats_and_errors() -> None:
    now = datetime(2026, 12, 21, 10, 0)
    windows, errors = _parse_maintenance_windows(
        "2026-12-25 02:00-03:00\n12-26 23:00-01:00\n"
        "2026-12-31 23:30 - 2027-01-01 00:30\nbad-entry",
        now,
    )
    assert errors == ["bad-entry"]
    assert len(windows) == 3
    assert windows[0][0] == datetime(2026, 12, 25, 2, 0)
    assert windows[0][1] == datetime(2026, 12, 25, 3, 0)
    # 跨午夜：结束时间不晚于开始时间自动按次日
    assert windows[1][0] == datetime(2026, 12, 26, 23, 0)
    assert windows[1][1] == datetime(2026, 12, 27, 1, 0)
    # 显式跨年区间
    assert windows[2][1] == datetime(2027, 1, 1, 0, 30)

    active, until = _maintenance_state(
        "2026-12-25 02:00-03:00", datetime(2026, 12, 25, 2, 30)
    )
    assert active is True and until == datetime(2026, 12, 25, 3, 0)
    active, until = _maintenance_state(
        "2026-12-25 02:00-03:00", datetime(2026, 12, 25, 3, 0)
    )
    assert active is False and until is None
    assert _maintenance_config_error("2026-12-25 02:00-03:00") == ""
    assert (
        _maintenance_config_error("2026-02-30 02:00-03:00") == "2026-02-30 02:00-03:00"
    )
    # 显式区间结束早于开始视为非法
    assert _maintenance_config_error("2026-12-25 03:00 - 2026-12-25 02:00")


def test_maintenance_window_suppresses_offline_and_urgent_alerts(
    tmp_path, monkeypatch
) -> None:
    now = datetime.now()
    window = (
        (now - timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M")
        + "-"
        + (now + timedelta(minutes=10)).strftime("%Y-%m-%d %H:%M")
    )
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {
            "offline_threshold": 1,
            "online_threshold": 1,
            "quiet_urgent_exception": True,
            "maintenance_windows": window,
        },
    )
    assert p._maintenance_active() is True
    sent = capture_alerts(monkeypatch, p)
    p.probe = FakeProbe(ok=False, reason="down")
    asyncio.run(p._run_probe_cycle())
    assert p.sm.state.value == "OFFLINE"
    assert sent == []

    # 不在维护窗口时同样的掉线会正常发告警
    q = make_plugin(
        tmp_path / "q",
        monkeypatch,
        {
            "offline_threshold": 1,
            "online_threshold": 1,
            "maintenance_windows": "2020-01-01 00:00-00:10",
        },
    )
    sent_q = capture_alerts(monkeypatch, q)
    q.probe = FakeProbe(ok=False, reason="down")
    asyncio.run(q._run_probe_cycle())
    assert q.sm.state.value == "OFFLINE"
    assert [ev for ev, _t, _b, _l in sent_q] == ["offline"]


def test_config_check_reports_bad_maintenance_and_weekly_time(
    tmp_path, monkeypatch
) -> None:
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {
            "maintenance_windows": "not-a-window",
            "weekly_summary_time": "25:99",
        },
    )

    async def run():
        return [msg async for msg in p.cmd_check(FakeEvent())]

    text = "\n".join(asyncio.run(run()))
    assert "maintenance_windows" in text
    assert "weekly_summary_time" in text


# ----------------------------------------------------------------------
# ⑤ 断网归因
# ----------------------------------------------------------------------


class _FakeResp:
    def __init__(self, code: int) -> None:
        self.status_code = code


class _FakeAsyncClient:
    def __init__(self, factory) -> None:
        self._factory = factory

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):  # noqa: ANN002
        return False

    async def get(self, url):  # noqa: ARG002
        item = self._factory.next_item()
        if isinstance(item, BaseException):
            raise item
        return _FakeResp(item)


class _SequenceFactory:
    def __init__(self, items: list) -> None:
        self._items = list(items)

    def next_item(self):
        return self._items.pop(0)

    def __call__(self, **kwargs):  # noqa: ARG002
        return _FakeAsyncClient(self)


def test_check_external_connectivity_classification(monkeypatch) -> None:
    factory = _SequenceFactory([RuntimeError("boom"), 204])
    monkeypatch.setattr(probe_mod.httpx, "AsyncClient", factory)
    res = asyncio.run(_real_check_connectivity("https://a.test, https://b.test"))
    assert res.reachable is True
    assert res.endpoint == "https://b.test"
    assert res.reason == "HTTP 204"

    factory = _SequenceFactory([asyncio.TimeoutError(), 503])
    monkeypatch.setattr(probe_mod.httpx, "AsyncClient", factory)
    res = asyncio.run(_real_check_connectivity("https://a.test, https://b.test"))
    assert res.reachable is False

    res = asyncio.run(_real_check_connectivity(""))
    assert res.reachable is None


def _patch_cause_probe(monkeypatch, result: ConnectivityResult) -> list[str]:
    calls: list[str] = []

    async def fake_probe(urls, timeout=3.0):  # noqa: ARG001
        calls.append(str(urls))
        return result

    monkeypatch.setattr(probe_mod, "check_external_connectivity", fake_probe)
    return calls


def test_offline_cause_attribution_and_recovery_reset(tmp_path, monkeypatch) -> None:
    calls = _patch_cause_probe(
        monkeypatch, ConnectivityResult(reachable=True, endpoint="x", reason="HTTP 204")
    )
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {
            "offline_threshold": 1,
            "online_threshold": 1,
            "connectivity_check_enable": True,
            "connectivity_check_urls": "https://probe.test/204",
        },
    )
    sent = capture_alerts(monkeypatch, p)
    p.probe = FakeProbe(ok=False, reason="get_status offline")
    asyncio.run(p._run_probe_cycle())
    assert p.sm.snapshot.offline_cause == "target_only"
    assert p.sm.snapshot.offline_cause_ts > 0
    assert len(calls) == 1
    offline_body = [b for ev, _t, b, _l in sent if ev == "offline"][0]
    assert "原因判定：被监控端/适配器异常（本机外网可达）" in offline_body
    assert p._dashboard_payload()["targets"][0]["offline_cause"] == "target_only"

    # 同一离线周期内再次探活不重复探测外网
    asyncio.run(p._run_probe_cycle())
    assert len(calls) == 1

    # 恢复后清空归因
    p.probe = FakeProbe(ok=True)
    asyncio.run(p._run_probe_cycle())
    assert p.sm.snapshot.offline_cause == ""
    assert p.sm.snapshot.offline_cause_ts == 0.0


def test_offline_cause_host_network(tmp_path, monkeypatch) -> None:
    _patch_cause_probe(
        monkeypatch, ConnectivityResult(reachable=False, reason="timeout")
    )
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {"offline_threshold": 1, "connectivity_check_enable": True},
    )
    sent = capture_alerts(monkeypatch, p)
    p.probe = FakeProbe(ok=False, reason="down")
    asyncio.run(p._run_probe_cycle())
    assert p.sm.snapshot.offline_cause == "host_network"
    body = [b for ev, _t, b, _l in sent if ev == "offline"][0]
    assert "原因判定：本机网络不可达（外网探测失败）" in body


def test_offline_cause_disabled_not_called(tmp_path, monkeypatch) -> None:
    calls = _patch_cause_probe(monkeypatch, ConnectivityResult(reachable=True))
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {"offline_threshold": 1, "connectivity_check_enable": False},
    )
    sent = capture_alerts(monkeypatch, p)
    p.probe = FakeProbe(ok=False, reason="down")
    asyncio.run(p._run_probe_cycle())
    assert calls == []
    assert p.sm.snapshot.offline_cause == "unknown"
    body = [b for ev, _t, b, _l in sent if ev == "offline"][0]
    assert "原因判定：未判定（外网连通性检测未启用）" in body


def test_aggregate_alert_includes_cause(tmp_path, monkeypatch) -> None:
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {
            "watch_targets": ["绘梨衣", "第二实例"],
            "offline_threshold": 1,
            "online_threshold": 1,
        },
    )
    p.sm.snapshot.offline_cause = "target_only"
    p._extra_sms["第二实例"].snapshot.offline_cause = "host_network"
    title, body = asyncio.run(
        p._render_aggregate_alert(
            "offline",
            [
                ("offline", "绘梨衣", p.sm),
                ("offline", "第二实例", p._extra_sms["第二实例"]),
            ],
        )
    )
    assert "2 个目标离线" in title
    assert "被监控端/适配器异常" in body
    assert "本机网络不可达" in body


# ----------------------------------------------------------------------
# ④ 周报
# ----------------------------------------------------------------------


def test_weekly_summary_sends_once_on_configured_weekday(tmp_path, monkeypatch) -> None:
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {
            "weekly_summary_enable": True,
            "weekly_summary_weekday": "mon",
            "weekly_summary_time": "09:00",
        },
    )
    sent = capture_alerts(monkeypatch, p)
    monday = datetime(2026, 12, 21, 9, 0)  # 周一
    tuesday = datetime(2026, 12, 22, 9, 0)
    assert (
        asyncio.run(p._maybe_weekly_summary(monday.replace(hour=8, minute=59))) is False
    )
    assert sent == []
    assert asyncio.run(p._maybe_weekly_summary(tuesday)) is False
    assert asyncio.run(p._maybe_weekly_summary(monday)) is True
    assert len(sent) == 1
    event, title, body, _label = sent[0]
    assert event == "weekly"
    assert "周报" in title
    assert p._primary_target in body and "近 7 天可用率" in body and "近 30 天" in body
    assert asyncio.run(p._maybe_weekly_summary(monday.replace(hour=10))) is False
    assert p.store.get_meta().get("weekly_summary_date") == "2026-12-21"
    assert len(sent) == 1


def test_weekly_summary_disabled_by_default(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    assert asyncio.run(p._maybe_weekly_summary(datetime(2026, 12, 21, 23, 0))) is False


def test_render_weekly_summary_uptime_7_and_30_days(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    now_dt = datetime(2026, 12, 21, 12, 0)
    ykey = _day_key(now_dt.timestamp() - 86400)
    day = {
        "offline_count": 1,
        "offline_seconds": 3600.0,
        "max_offline_seconds": 3600.0,
        "recover_count": 1,
        "recover_sum_seconds": 3600.0,
    }
    p.store.set_stats({"targets": {p._primary_target: {"days": {ykey: day}}}})
    title, body = asyncio.run(p._render_weekly_summary(now_dt))
    assert "周报" in title
    assert "99.40%" in body  # 近 7 天：1 - 3600 / (7*86400)
    assert "99.86%" in body  # 近 30 天：1 - 3600 / (30*86400)
    assert "掉线 1 次" in body


# ----------------------------------------------------------------------
# ③ Webhook 自定义模板与 HMAC 签名
# ----------------------------------------------------------------------


def test_webhook_custom_template_and_fallback() -> None:
    notifier = WebhookNotifier(
        "https://hook.test/api",
        webhook_type="wecom",
        template='{"msgtype":"markdown","markdown":{"content":"$content","title":"$title"}}',
    )
    url, payload, headers = notifier.build_request(
        "标题", '正文 "引号"\n换行', now=1700000000
    )
    assert url == "https://hook.test/api"
    assert payload["msgtype"] == "markdown"
    assert payload["markdown"]["content"] == '标题\n正文 "引号"\n换行'
    assert payload["markdown"]["title"] == "标题"
    assert headers["Content-Type"] == "application/json"

    # 非法模板回退内置预设
    bad = WebhookNotifier(
        "https://hook.test/api", webhook_type="wecom", template="{not-json"
    )
    url, payload, _ = bad.build_request("T", "B", now=1)
    assert payload == {"msgtype": "text", "text": {"content": "T\nB"}}


def test_webhook_hmac_signature_headers_and_body() -> None:
    notifier = WebhookNotifier(
        "https://hook.test/api",
        secret="s3cret",
        webhook_type="generic",
        sign=True,
    )
    ts = 1700000000
    _url, payload, headers = notifier.build_request("标题", "正文", now=ts)
    expected_body = json.dumps(
        payload, ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    expected_sig = hmac.new(
        b"s3cret", str(ts).encode("utf-8") + b"." + expected_body, hashlib.sha256
    ).hexdigest()
    assert headers["X-Watchdog-Timestamp"] == str(ts)
    assert headers["X-Watchdog-Signature"] == "sha256=" + expected_sig
    assert headers["Authorization"] == "Bearer s3cret"

    # 未开启签名 / 无密钥时不附加签名头
    _u, _p, h2 = WebhookNotifier("https://x", secret="s").build_request("T", "B", now=1)
    assert "X-Watchdog-Signature" not in h2
    _u, _p, h3 = WebhookNotifier("https://x", sign=True).build_request("T", "B", now=1)
    assert "X-Watchdog-Signature" not in h3


def test_webhook_signed_send_posts_canonical_body(monkeypatch) -> None:
    captured: dict = {}

    class FakeClient:
        def __init__(self, **kwargs):  # noqa: ARG002
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):  # noqa: ANN002
            return False

        async def post(self, url, **kwargs):  # noqa: ANN003
            captured["url"] = url
            captured.update(kwargs)
            return _FakeResp(200)

    monkeypatch.setattr(webhook_mod.httpx, "AsyncClient", FakeClient)
    notifier = WebhookNotifier(
        "https://hook.test/api",
        secret="k",
        template='{"msg":"$title","ts":$timestamp}',
        sign=True,
    )
    ok = asyncio.run(notifier.send("T", "B"))
    assert ok is True
    assert captured["url"] == "https://hook.test/api"
    body = captured["content"]
    assert isinstance(body, bytes)
    payload = json.loads(body.decode("utf-8"))
    assert payload["msg"] == "T"
    ts = captured["headers"]["X-Watchdog-Timestamp"]
    expected = hmac.new(
        b"k", ts.encode("utf-8") + b"." + body, hashlib.sha256
    ).hexdigest()
    assert captured["headers"]["X-Watchdog-Signature"] == "sha256=" + expected


def test_build_notifiers_passes_webhook_template_and_sign(
    tmp_path, monkeypatch
) -> None:
    p = make_plugin(
        tmp_path,
        monkeypatch,
        {
            "webhook_enable": True,
            "webhook_url": "https://hook.test/api",
            "webhook_secret": "sec",
            "webhook_type": "generic",
            "webhook_template": '{"text":"$text"}',
            "webhook_sign_enable": True,
        },
    )
    notifiers = p._build_notifiers()
    assert len(notifiers) == 1
    wh = notifiers[0]
    assert isinstance(wh, WebhookNotifier)
    assert wh.template == '{"text":"$text"}'
    assert wh.sign is True


# ----------------------------------------------------------------------
# ⑦ 看板趋势图数据
# ----------------------------------------------------------------------


def test_sysinfo_history_ring_and_record(tmp_path) -> None:
    sampler = SystemSampler(tmp_path)
    base = {
        "available": True,
        "collected_at": 1000.0,
        "cpu": {"percent": 12.34},
        "memory": {"percent": 56.78},
        "disk": {"percent": 40.0},
        "process": {"cpu_percent": 1.25, "rss_bytes": 2048},
        "net": {"sent_rate_bps": 10.0, "recv_rate_bps": 20.0},
    }
    sampler._append_history(base)
    hist = sampler.history()
    assert len(hist) == 1
    assert hist[0]["cpu"] == 12.3 and hist[0]["memory"] == 56.8
    assert hist[0]["process_rss_bytes"] == 2048
    # 不可用快照不记录
    sampler._append_history({"available": False})
    assert len(sampler.history()) == 1
    # 超出上限时丢弃最旧点
    for i in range(HISTORY_MAX_POINTS + 5):
        point = dict(base)
        point["collected_at"] = 2000.0 + i
        sampler._append_history(point)
    assert len(sampler.history()) == HISTORY_MAX_POINTS
    assert sampler.history()[-1]["ts"] == 2000.0 + HISTORY_MAX_POINTS + 4

    res = sampler.collect(record=True)
    if res.get("available"):
        assert len(sampler.history()) == HISTORY_MAX_POINTS
        assert sampler.history()[-1]["ts"] == round(res["collected_at"], 1)


def test_dashboard_trend_payload(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch, {"watch_target": "aiocqhttp"})
    now = time.time()
    ykey = _day_key(now - 86400)
    day = {
        "offline_count": 1,
        "offline_seconds": 3600.0,
        "max_offline_seconds": 3600.0,
        "recover_count": 1,
        "recover_sum_seconds": 3600.0,
    }
    p.store.set_stats({"targets": {p._primary_target: {"days": {ykey: day}}}})
    payload = p._dashboard_payload()
    trend = payload["trend"]
    assert isinstance(trend["system"], list)
    assert isinstance(trend["maintenance"], dict)
    rows = trend["availability"]
    assert len(rows) == 7
    assert [row["date"] for row in rows] == sorted(row["date"] for row in rows)
    yesterday = [row for row in rows if row["date"] == ykey][0]
    assert abs(yesterday["uptime"] - 95.83) < 0.05
    assert yesterday["offline_count"] == 1
    assert payload["targets"][0]["offline_cause"] == ""
    for row in rows:
        assert 0.0 <= row["uptime"] <= 100.0
        assert "label" in row


def test_record_system_history_uses_sampler(tmp_path, monkeypatch) -> None:
    p = make_plugin(tmp_path, monkeypatch)
    calls: list[int] = []

    class FakeSampler:
        def sample_history(self) -> dict:
            calls.append(1)
            return {"available": True}

        def collect(self) -> dict:
            return {"available": False}

        def history(self) -> list:
            return []

    p._sys_sampler = FakeSampler()
    p._record_system_history()
    assert len(calls) == 1

    # 采样器异常不影响主循环
    class BrokenSampler:
        def sample_history(self):
            raise RuntimeError("boom")

    p._sys_sampler = BrokenSampler()
    p._record_system_history()
