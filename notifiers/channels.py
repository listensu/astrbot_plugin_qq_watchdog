"""B 类渠道：企业微信、钉钉、Bark、Server酱、Telegram（httpx 异步）。

五个渠道复用 WebhookNotifier 的异步发送、超时与异常兜底，各自只负责
按平台约定拼装 URL / 请求体，并保留独立的渠道名（便于优先级、熔断与
分渠道测试）。Token / SendKey / 设备 Key 只用于请求，不写入日志。
"""

from __future__ import annotations

from .webhook import WebhookNotifier

_DEFAULT_BARK_SERVER = "https://api.day.app"
_DEFAULT_TELEGRAM_API = "https://api.telegram.org"


class WeComNotifier(WebhookNotifier):
    """企业微信群机器人（``{"msgtype":"text","text":{"content":...}}``）。"""

    def __init__(self, url: str, timeout: float = 10.0) -> None:
        super().__init__(url=url.strip(), timeout=timeout, webhook_type="wecom")
        self.name = "wecom"


class DingTalkNotifier(WebhookNotifier):
    """钉钉自定义机器人；填写加签密钥时自动追加 timestamp + sign。"""

    def __init__(self, url: str, secret: str = "", timeout: float = 10.0) -> None:
        super().__init__(
            url=url.strip(),
            secret=secret,
            timeout=timeout,
            webhook_type="dingtalk",
        )
        self.name = "dingtalk"


class BarkNotifier(WebhookNotifier):
    """Bark（iOS 推送）；POST ``/push``，设备 Key 放在 body 的 ``device_key``。"""

    def __init__(
        self,
        key: str,
        server: str = _DEFAULT_BARK_SERVER,
        timeout: float = 10.0,
    ) -> None:
        base = (server or _DEFAULT_BARK_SERVER).strip().rstrip("/")
        if not base.endswith("/push"):
            base += "/push"
        super().__init__(
            url=base,
            secret=key.strip(),
            timeout=timeout,
            webhook_type="bark",
        )
        self.name = "bark"

    @staticmethod
    def endpoint(server: str) -> str:
        """把 Bark 服务器地址归一化为 ``/push`` 接口地址。"""
        base = (server or _DEFAULT_BARK_SERVER).strip().rstrip("/")
        return base if base.endswith("/push") else base + "/push"


class ServerChanNotifier(WebhookNotifier):
    """Server酱（Turbo / Server酱³）；表单 POST ``title`` / ``desp``。

    * Turbo（SendKey 以 ``SCT`` 开头）：``https://sctapi.ftqq.com/<SendKey>.send``
    * Server酱³（SendKey 形如 ``sctp<uid>t...``）：
      ``https://<uid>.push.ft07.com/send/<SendKey>.send``
    """

    def __init__(self, sendkey: str, timeout: float = 10.0) -> None:
        key = sendkey.strip()
        super().__init__(
            url=self.endpoint(key),
            timeout=timeout,
            webhook_type="serverchan",
        )
        self.name = "serverchan"

    @staticmethod
    def endpoint(sendkey: str) -> str:
        """按 SendKey 形态生成 Server酱发送地址。"""
        key = sendkey.strip()
        low = key.lower()
        if low.startswith("sctp"):
            rest = key[4:]
            uid, sep, _tail = rest.partition("t")
            if sep and uid.isdigit():
                return f"https://{uid}.push.ft07.com/send/{key}.send"
        return f"https://sctapi.ftqq.com/{key}.send"


class TelegramNotifier(WebhookNotifier):
    """Telegram Bot API ``sendMessage``；支持自定义反代地址 api_base。"""

    def __init__(
        self,
        bot_token: str,
        chat_id: str,
        api_base: str = _DEFAULT_TELEGRAM_API,
        timeout: float = 10.0,
    ) -> None:
        base = (api_base or _DEFAULT_TELEGRAM_API).strip().rstrip("/")
        token = bot_token.strip()
        super().__init__(
            url=f"{base}/bot{token}/sendMessage",
            secret=str(chat_id).strip(),
            timeout=timeout,
            webhook_type="telegram",
        )
        self.name = "telegram"
