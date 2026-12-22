"""B 类渠道：邮件（SMTP，异步）。

使用标准库 smtplib 配合 asyncio.to_thread 在线程池发送，不阻塞事件循环、不引入第三方依赖
（原先的 aiosmtplib 在部分部署环境未随插件一起安装，导致邮件渠道实际不可用）。
支持 SSL(465) / STARTTLS(587) / 明文，多收件人。凭据不被记录到日志（§11）。
"""

from __future__ import annotations

import asyncio
import smtplib
from email.message import EmailMessage

from astrbot.api import logger

from .base import BaseNotifier


class EmailNotifier(BaseNotifier):
    """SMTP 邮件告警渠道。

    Args:
        smtp_host: SMTP 主机。
        smtp_port: SMTP 端口。
        username: 登录账号。
        password: 登录密码/授权码（不写日志）。
        sender: 发件人地址。
        recipients: 收件人列表。
        use_tls: True 使用 STARTTLS；False 时使用 SSL（465）或明文。
        use_ssl: use_tls=False 且 use_ssl=True 时使用 SMTP_SSL。
        timeout: 发送超时上限秒数。
    """

    def __init__(
        self,
        smtp_host: str,
        smtp_port: int,
        username: str,
        password: str,
        sender: str,
        recipients: list[str],
        use_tls: bool = True,
        use_ssl: bool = False,
        timeout: float = 15.0,
    ) -> None:
        super().__init__(name="email")
        self.smtp_host = smtp_host
        self.smtp_port = int(smtp_port)
        self.username = username
        self.password = password  # 仅存内存，绝不打印
        self.sender = sender or username
        self.recipients = [r.strip() for r in recipients if r and r.strip()]
        self.use_tls = bool(use_tls)
        self.use_ssl = bool(use_ssl)
        self.timeout = max(0.1, float(timeout))

    def _send_sync(self, msg: EmailMessage) -> None:
        """在线程池中执行的同步 SMTP 发送（SSL / STARTTLS / 明文）。"""
        if self.use_ssl and not self.use_tls:
            server: smtplib.SMTP = smtplib.SMTP_SSL(
                self.smtp_host, self.smtp_port, timeout=self.timeout
            )
        else:
            server = smtplib.SMTP(self.smtp_host, self.smtp_port, timeout=self.timeout)
        with server:
            server.ehlo()
            if self.use_tls and not self.use_ssl:
                server.starttls()
                server.ehlo()
            if self.username:
                server.login(self.username, self.password)
            server.send_message(msg, from_addr=self.sender, to_addrs=self.recipients)

    async def send(self, title: str, text: str) -> bool:
        if not self.smtp_host or not self.recipients:
            logger.warning("[email] SMTP 主机或收件人为空，跳过")
            return False
        try:
            msg = EmailMessage()
            msg["Subject"] = title
            msg["From"] = self.sender
            msg["To"] = ", ".join(self.recipients)
            msg.set_content(text)

            await asyncio.wait_for(
                asyncio.to_thread(self._send_sync, msg), timeout=self.timeout
            )
            logger.info("[email] 告警已发送至 %d 位收件人", len(self.recipients))
            return True
        except asyncio.TimeoutError:
            logger.warning("[email] 发送超时（%.1fs）", self.timeout)
            return False
        except Exception as exc:  # noqa: BLE001 - 凭据错误等不致命
            # 只记录异常类型与消息，避免泄漏密码（§11）。
            logger.error("[email] 发送失败: %s: %s", type(exc).__name__, exc)
            return False
