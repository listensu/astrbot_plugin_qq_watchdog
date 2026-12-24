"""配置兼容层测试：旧嵌套配置迁移 + 新扁平字段组装 + 别名解析 + 缺参跳过。"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from astrbot_plugin_qq_watchdog.main import QQWatchdogPlugin  # noqa: E402


class FakeContext:
    async def get_locale(self, umo=None) -> str:  # noqa: ARG002
        return "zh-CN"

    def get_platform_inst(self, platform_id):  # noqa: ARG002
        return None


class FakeConfig(dict):
    def save_config(self) -> None:
        self["_saved"] = True


def make_plugin(cfg: dict) -> QQWatchdogPlugin:
    p = QQWatchdogPlugin(FakeContext(), config=FakeConfig(cfg))
    return p


def test_legacy_email_migrates_to_flat() -> None:
    """旧嵌套 channels.email 应迁移为扁平字段并保存。"""
    cfg = {
        "channels": {
            "email": {
                "enable": True,
                "smtp_host": "smtp.qq.com",
                "smtp_port": 465,
                "use_ssl": True,
                "username": "me@qq.com",
                "password": "authcode",
                "recipients": "dest@163.com",
            }
        }
    }
    p = make_plugin(cfg)
    assert p.config.get("email_enable") is True
    assert p.config.get("email_smtp_host") == "smtp.qq.com"
    assert p.config.get("email_password") == "authcode"
    assert p.config.get("email_recipients") == "dest@163.com"
    assert p.config.get("_saved") is True, "迁移后应写回配置"
    # 组装仍能得到统一结构
    ch = p._channels_cfg()
    assert ch["email"]["smtp_host"] == "smtp.qq.com"
    assert ch["email"]["recipients"] == "dest@163.com"


def test_flat_config_builds_channels() -> None:
    """新扁平字段应正确组装为 channels，SSL/use_tls 互斥。"""
    cfg = {
        "email_enable": True,
        "email_smtp_host": "smtp.163.com",
        "email_smtp_port": 465,
        "email_use_ssl": True,
        "email_username": "a@163.com",
        "email_password": "pwd",
        "email_recipients": "b@163.com",
        "webhook_enable": False,
        "platform_enable": True,
        "platform_channel": "webchat",
        "platform_umo": "umo://webchat/x",
    }
    p = make_plugin(cfg)
    ch = p._channels_cfg()
    assert ch["email"]["use_ssl"] is True
    assert ch["email"]["use_tls"] is False
    assert ch["webchat"]["enable"] is True
    assert ch["webchat"]["umo"] == "umo://webchat/x"
    assert ch["qq_official"]["enable"] is False


def test_no_migration_when_flat_present() -> None:
    """已有扁平开关时不应再迁移（幂等，不覆盖用户值）。"""
    cfg = {
        "email_enable": False,
        "email_smtp_host": "user-value",
        "channels": {"email": {"smtp_host": "old"}},
    }
    p = make_plugin(cfg)
    assert p.config.get("email_smtp_host") == "user-value", "不应被旧配置覆盖"


def test_platform_alias_resolves_in_build() -> None:
    """channel_order 里的 platform 别名应解析到实际启用的平台渠道。"""
    cfg = {
        "email_enable": False,
        "webhook_enable": False,
        "platform_enable": True,
        "platform_channel": "qq_official",
        "platform_umo": "umo://qq_official/g1",
        "channel_order": ["email", "webhook", "platform"],
    }
    p = make_plugin(cfg)
    notifiers = p._build_notifiers()
    names = [n.name for n in notifiers]
    assert any(n.startswith("platform:qq_official") for n in names), (
        f"platform 别名未解析到 qq_official: {names}"
    )


def test_incomplete_email_is_skipped() -> None:
    """邮件渠道启用但缺授权码/收件人时应跳过，不构造 notifier。"""
    cfg = {
        "email_enable": True,
        "email_smtp_host": "smtp.qq.com",
        "email_username": "me@qq.com",
        # 无 password / recipients
    }
    p = make_plugin(cfg)
    assert p._build_notifiers("email") == []
    problems = p._channels_config_warnings()
    assert any("授权码" in w for w in problems), problems
    assert any("收件人" in w for w in problems), problems


def test_complete_email_builds_notifier() -> None:
    """参数齐全的邮件渠道应成功构造 notifier。"""
    cfg = {
        "email_enable": True,
        "email_smtp_host": "smtp.qq.com",
        "email_smtp_port": 465,
        "email_use_ssl": True,
        "email_username": "me@qq.com",
        "email_password": "code",
        "email_recipients": "a@x.com, b@y.com",
        "channel_order": ["email"],
    }
    p = make_plugin(cfg)
    ns = p._build_notifiers("email")
    assert len(ns) == 1
    assert ns[0].name == "email"
    assert len(ns[0].recipients) == 2


def test_channel_filter_platform_excludes_other_channels() -> None:
    """单渠道测试 platform 只返回平台渠道，不能把邮件等其它渠道一并带上。"""
    cfg = {
        "email_enable": True,
        "email_smtp_host": "smtp.qq.com",
        "email_smtp_port": 465,
        "email_use_ssl": True,
        "email_username": "me@qq.com",
        "email_password": "code",
        "email_recipients": "a@x.com",
        "platform_enable": True,
        "platform_channel": "webchat",
        "platform_umo": "webchat:GroupMessage:1",
        "channel_order": ["email", "webhook", "platform"],
    }
    p = make_plugin(cfg)
    all_names = sorted(n.name for n in p._build_notifiers())
    assert all_names == ["email", "platform:webchat"], all_names
    plat = p._build_notifiers("platform")
    assert [n.name for n in plat] == ["platform:webchat"], [n.name for n in plat]
    only_email = p._build_notifiers("email")
    assert [n.name for n in only_email] == ["email"], [n.name for n in only_email]
