"""A 类渠道：复用 AstrBot 已配置的平台适配器主动发送消息（FR-4 A）。

通过 context.send_message(umo, MessageChain) 投递到 /wd_bind 绑定的会话。

AstrBot v4.30.5 能力核实（qqofficial_platform_adapter.py / qo_webhook_adapter.py）：
    * qq_official 与 qq_official_webhook 均实现 send_by_session，且
      meta().support_proactive_message = True（context.send_message 的旧 docstring
      "不支持此方法" 已过时）。
    * 私聊（FriendMessage / C2C）可直接主动推送。
    * 群聊（GroupMessage）需适配器先收到过该群消息以缓存 scene="group" /
      msg_id，否则适配器会记 WARNING 并跳过；且受 QQ 开放平台主动消息权限与配额限制。
    * context.send_message 的 bool 返回值只代表"找到匹配平台"，适配器因缺
      msg_id 跳过时仍可能返回 True，因此群聊务必用 /wd_test platform 实测，
      并保留邮件 / Webhook 等其它渠道兜底。
"""

from __future__ import annotations

import asyncio
from typing import Any

from astrbot.api import logger

from .base import BaseNotifier


class PlatformNotifier(BaseNotifier):
    """通过 AstrBot 平台适配器向绑定会话发送告警。

    Args:
        context: AstrBot Context。
        platform_name: 适配器 ID（与 UMO 中的 platform_name 一致）。
        umo: 目标会话 unified_msg_origin。
        timeout: 发送超时上限秒数。
    """

    def __init__(
        self,
        context: Any,
        platform_name: str,
        umo: str,
        timeout: float = 10.0,
    ) -> None:
        super().__init__(name=f"platform:{platform_name}")
        self.context = context
        self.platform_name = platform_name
        self.umo = (umo or "").strip()
        self.timeout = max(0.1, float(timeout))
        # 告警附加按钮行（由 main 在发送前按告警事件设置）；None=纯文本。
        self.alert_button_row: dict | None = None

    def set_alert_button_row(self, row: dict | None) -> None:
        """设置随本条告警附带的按钮行（仅支持按钮的平台生效）。"""
        self.alert_button_row = row

    async def send(self, title: str, text: str) -> bool:
        if not self.umo:
            logger.warning("[%s] 未绑定 UMO，跳过", self.name)
            return False
        try:
            # 延迟导入，避免在无 AstrBot 环境的单元测试中失败。
            from astrbot.api.event import MessageChain

            chain = MessageChain().message(f"{title}\n{text}")
            row = self.alert_button_row
            if row and self.platform_name == "qq_official":
                # 仅对支持回调按钮的平台追加按钮行；失败退回纯文本。
                try:
                    import astrbot.api.message_components as Comp

                    buttons = []
                    for spec in row.get("buttons", []):
                        style = getattr(
                            Comp.Button.Style,
                            str(spec.get("style", "default")).upper(),
                            Comp.Button.Style.DEFAULT,
                        )
                        buttons.append(
                            Comp.Button(
                                id=str(spec.get("id", "")),
                                label=str(spec.get("label", "OK")),
                                action=Comp.Button.CallbackAction(
                                    data=spec.get("data") or {}
                                ),
                                style=style,
                            )
                        )
                    if buttons:
                        chain.chain.append(
                            Comp.ActionRow(
                                buttons=buttons,
                                action_timeout=row.get("action_timeout"),
                                fallback_text=row.get("fallback_text") or None,
                            )
                        )
                except Exception as exc:  # noqa: BLE001 - 按钮失败退回纯文本
                    logger.warning("[%s] 构建按钮失败，退回纯文本: %s", self.name, exc)
            sent = await asyncio.wait_for(
                self.context.send_message(self.umo, chain),
                timeout=self.timeout,
            )
            if not sent:
                logger.warning(
                    "[%s] send_message 返回 False（平台未加载、UMO 无法匹配或发送失败）",
                    self.name,
                )
            return bool(sent)
        except asyncio.TimeoutError:
            logger.warning("[%s] 发送超时（%.1fs）", self.name, self.timeout)
            return False
        except Exception as exc:  # noqa: BLE001 - 单渠道异常不致命（FR-8.1）
            logger.error("[%s] 发送异常: %s: %s", self.name, type(exc).__name__, exc)
            return False
