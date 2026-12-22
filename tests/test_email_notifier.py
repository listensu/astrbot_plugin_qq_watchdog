"""邮件告警渠道测试：标准库 smtplib + asyncio.to_thread 发送路径（不依赖 aiosmtplib）。"""

from __future__ import annotations

import asyncio
import smtplib
import sys
from email.message import EmailMessage
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from astrbot_plugin_qq_watchdog.notifiers.email import EmailNotifier  # noqa: E402


class FakeSMTP:
    instances: list["FakeSMTP"] = []
    fail_login = False

    def __init__(self, host, port, timeout=None):
        self.host = host
        self.port = port
        self.timeout = timeout
        self.ehlo_calls = 0
        self.starttls_called = False
        self.logged_in = None
        self.sent: list[tuple[EmailMessage, str | None, list[str] | None]] = []
        FakeSMTP.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def ehlo(self):
        self.ehlo_calls += 1

    def starttls(self):
        self.starttls_called = True

    def login(self, username, password):
        if FakeSMTP.fail_login:
            raise RuntimeError("auth failed")
        self.logged_in = (username, password)

    def send_message(self, msg, from_addr=None, to_addrs=None):
        self.sent.append((msg, from_addr, to_addrs))


def _patch_smtp(monkeypatch):
    FakeSMTP.instances = []
    FakeSMTP.fail_login = False
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)


def test_email_ssl_send_uses_standard_smtp(monkeypatch) -> None:
    _patch_smtp(monkeypatch)
    n = EmailNotifier(
        smtp_host="smtp.qq.com",
        smtp_port=465,
        username="me@qq.com",
        password="auth-code",
        sender="me@qq.com",
        recipients=["a@example.com", "b@example.com"],
        use_tls=False,
        use_ssl=True,
    )
    ok = asyncio.run(n.send("看门狗告警", "目标离线"))
    assert ok is True
    assert len(FakeSMTP.instances) == 1
    server = FakeSMTP.instances[0]
    assert (server.host, server.port) == ("smtp.qq.com", 465)
    assert server.starttls_called is False
    assert server.logged_in == ("me@qq.com", "auth-code")
    assert len(server.sent) == 1
    msg, from_addr, to_addrs = server.sent[0]
    assert msg["Subject"] == "看门狗告警"
    assert from_addr == "me@qq.com"
    assert to_addrs == ["a@example.com", "b@example.com"]
    assert "目标离线" in msg.get_content()


def test_email_starttls_and_plain_paths(monkeypatch) -> None:
    _patch_smtp(monkeypatch)
    starttls = EmailNotifier(
        "smtp.example.com",
        587,
        "u",
        "p",
        "u@example.com",
        ["r@example.com"],
        use_tls=True,
        use_ssl=False,
    )
    assert asyncio.run(starttls.send("t", "x")) is True
    s1 = FakeSMTP.instances[-1]
    assert s1.starttls_called is True
    assert s1.ehlo_calls == 2

    # 明文：无 TLS、无账号时不调用 login
    plain = EmailNotifier(
        "smtp.example.com",
        25,
        "",
        "",
        "u@example.com",
        ["r@example.com"],
        use_tls=False,
        use_ssl=False,
    )
    assert asyncio.run(plain.send("t", "x")) is True
    s2 = FakeSMTP.instances[-1]
    assert s2.starttls_called is False
    assert s2.logged_in is None


def test_email_missing_config_or_failure_returns_false(monkeypatch) -> None:
    _patch_smtp(monkeypatch)
    no_host = EmailNotifier("", 465, "u", "p", "u@example.com", ["r@example.com"])
    assert asyncio.run(no_host.send("t", "x")) is False
    no_rcpt = EmailNotifier("smtp.example.com", 465, "u", "p", "u@example.com", [])
    assert asyncio.run(no_rcpt.send("t", "x")) is False
    assert FakeSMTP.instances == []

    FakeSMTP.fail_login = True
    bad_auth = EmailNotifier(
        "smtp.example.com",
        465,
        "u",
        "p",
        "u@example.com",
        ["r@example.com"],
        use_tls=False,
        use_ssl=True,
    )
    assert asyncio.run(bad_auth.send("t", "x")) is False


def test_email_has_no_aiosmtplib_dependency() -> None:
    root = Path(__file__).resolve().parents[1]
    assert "aiosmtplib" not in (root / "requirements.txt").read_text(encoding="utf-8")
    src = (root / "notifiers" / "email.py").read_text(encoding="utf-8")
    assert "import aiosmtplib" not in src and "from aiosmtplib" not in src
