"""B 类渠道：Webhook（httpx POST JSON）。

支持通用 JSON 与常见群机器人预设（webhook_type）：
    * generic  —— 通用：POST {"title": ..., "text": ...}；secret 作为 Bearer 头
    * wecom    —— 企业微信群机器人：{"msgtype":"text","text":{"content":...}}
    * dingtalk —— 钉钉自定义机器人：{"msgtype":"text","text":{"content":...}}；
                  secret 非空时在 URL 追加 timestamp + sign（HMAC-SHA256）
    * feishu   —— 飞书自定义机器人：{"msg_type":"text","content":{"text":...}}；
                  secret 非空时在 body 追加 timestamp + sign（HMAC-SHA256）
    * bark / pushplus / serverchan —— 个人推送预设（见 README）
    * discord / slack / telegram / gotify / ntfy —— 更多推送渠道预设

secret 只用于签名，不写日志。
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import time
import urllib.parse
from typing import Any

import httpx
from astrbot.api import logger

from .base import BaseNotifier

WEBHOOK_TYPES = (
    "generic",
    "wecom",
    "dingtalk",
    "feishu",
    "bark",
    "pushplus",
    "serverchan",
    "discord",
    "slack",
    "telegram",
    "gotify",
    "ntfy",
)


def _content(title: str, text: str) -> str:
    """把标题与正文拼成一条纯文本（部分平台文本上限约 2048 字节）。"""
    return f"{title}\n{text}" if title else text


class WebhookNotifier(BaseNotifier):
    """按渠道类型向 Webhook URL POST 告警。"""

    def __init__(
        self,
        url: str,
        secret: str = "",
        timeout: float = 10.0,
        webhook_type: str = "generic",
    ) -> None:
        super().__init__(name="webhook")
        self.url = (url or "").strip()
        self.secret = secret  # 不写日志
        self.timeout = max(0.1, float(timeout))
        kind = str(webhook_type or "generic").strip().lower()
        self.webhook_type = kind if kind in WEBHOOK_TYPES else "generic"

    def build_request(
        self,
        title: str,
        text: str,
        *,
        now: float | None = None,
    ) -> tuple[str, dict[str, Any], dict[str, str]]:
        """按渠道类型构造 (url, json_body, headers)；签名参数已并入 URL 或 body。"""
        headers: dict[str, str] = {"Content-Type": "application/json"}
        ts = int(time.time() if now is None else now)
        content = _content(title, text)

        if self.webhook_type == "wecom":
            # 企业微信群机器人：单条 text 内容上限 2048 字节，留余量截断。
            return (
                self.url,
                {"msgtype": "text", "text": {"content": content[:2000]}},
                headers,
            )

        if self.webhook_type == "dingtalk":
            url = self.url
            if self.secret:
                string_to_sign = f"{ts}\n{self.secret}"
                digest = hmac.new(
                    self.secret.encode("utf-8"),
                    string_to_sign.encode("utf-8"),
                    hashlib.sha256,
                ).digest()
                sign = urllib.parse.quote_plus(base64.b64encode(digest).decode("utf-8"))
                sep = "&" if "?" in url else "?"
                url = f"{url}{sep}timestamp={ts}&sign={sign}"
            return url, {"msgtype": "text", "text": {"content": content}}, headers

        if self.webhook_type == "feishu":
            body: dict[str, Any] = {
                "msg_type": "text",
                "content": {"text": content},
            }
            if self.secret:
                # 飞书签名：以 "timestamp\nsecret" 作为 HMAC 密钥、空消息做 SHA256。
                string_to_sign = f"{ts}\n{self.secret}"
                digest = hmac.new(
                    string_to_sign.encode("utf-8"),
                    digestmod=hashlib.sha256,
                ).digest()
                body["timestamp"] = str(ts)
                body["sign"] = base64.b64encode(digest).decode("utf-8")
            return self.url, body, headers

        if self.webhook_type == "bark":
            # Bark：POST title/body；secret 非空时作为 device_key。
            body = {"title": title, "body": text}
            if self.secret:
                body["device_key"] = self.secret
            return self.url, body, headers

        if self.webhook_type == "pushplus":
            # PushPlus：POST token/title/content（template=txt）。
            body = {"title": title, "content": text, "template": "txt"}
            if self.secret:
                body["token"] = self.secret
            return self.url, body, headers

        if self.webhook_type == "serverchan":
            # Server酱 Turbo：表单 POST title/desp 到 https://sctapi.ftqq.com/<SendKey>.send。
            headers["Content-Type"] = "application/x-www-form-urlencoded; charset=utf-8"
            return self.url, {"title": title, "desp": text}, headers

        if self.webhook_type == "discord":
            # Discord Webhook：content 上限 2000 字。
            return self.url, {"content": content[:1900]}, headers

        if self.webhook_type == "slack":
            # Slack Incoming Webhook：text 字段。
            return self.url, {"text": content[:3000]}, headers

        if self.webhook_type == "telegram":
            # Telegram Bot API：URL 形如 https://api.telegram.org/bot<token>/sendMessage，
            # secret 填 chat_id（可选）。
            body: dict[str, Any] = {
                "text": content[:4000],
                "disable_web_page_preview": True,
            }
            if self.secret:
                body["chat_id"] = self.secret
            return self.url, body, headers

        if self.webhook_type == "gotify":
            # Gotify：URL 填 https://host/message，secret 作 X-Gotify-Key。
            if self.secret:
                headers["X-Gotify-Key"] = self.secret
            return (
                self.url,
                {"title": title or "QQ Watchdog", "message": text, "priority": 5},
                headers,
            )

        if self.webhook_type == "ntfy":
            # ntfy：POST 到 https://ntfy.sh/<topic>，正文纯文本（含标题）。
            headers = {"Content-Type": "text/plain; charset=utf-8"}
            return self.url, content, headers

        # generic：通用 JSON；secret 作为 Bearer 头。
        if self.secret:
            headers["Authorization"] = f"Bearer {self.secret}"
        return self.url, {"title": title, "text": text}, headers

    async def send(self, title: str, text: str) -> bool:
        if not self.url:
            logger.warning("[webhook] URL 为空，跳过")
            return False
        url, payload, headers = self.build_request(title, text)
        content_type = headers.get("Content-Type", "")
        is_form = "x-www-form-urlencoded" in content_type
        is_text = content_type.startswith("text/plain")
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                if is_form:
                    resp = await asyncio.wait_for(
                        client.post(url, data=payload, headers=headers),
                        timeout=self.timeout,
                    )
                elif is_text:
                    resp = await asyncio.wait_for(
                        client.post(url, content=str(payload), headers=headers),
                        timeout=self.timeout,
                    )
                else:
                    resp = await asyncio.wait_for(
                        client.post(url, json=payload, headers=headers),
                        timeout=self.timeout,
                    )
            ok = 200 <= resp.status_code < 300
            if not ok:
                logger.warning("[webhook] 返回 HTTP %d", resp.status_code)
            return ok
        except asyncio.TimeoutError:
            logger.warning("[webhook] 发送超时（%.1fs）", self.timeout)
            return False
        except Exception as exc:  # noqa: BLE001
            logger.error("[webhook] 发送失败: %s: %s", type(exc).__name__, exc)
            return False
