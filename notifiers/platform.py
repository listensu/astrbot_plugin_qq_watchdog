"""A 类渠道：复用 AstrBot 已配置的平台适配器主动发送消息（FR-4 A）。

通过 context.send_message(umo, MessageChain) 投递到 /wd_bind 绑定的会话。

重要限制（已核实 AstrBot v4.30.5 源码）：
    context.send_message 的 docstring 明确写 "qq_official(QQ 官方 API 平台)
    不支持此方法"。因此 qq_official / qq_official_webhook 作为告警渠道时，
    主动推送很可能失败——本渠道会如实返回 False 并记录原因，由分发器降级到
    其他渠道。这属于需求 §11 提到的"平台主动消息限制"，需在集成测试重点验证。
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
                    "[%s] send_message 返回 False（平台不支持主动消息或 UMO 失效）",
                    self.name,
                )
            return bool(sent)
        except asyncio.TimeoutError:
            logger.warning("[%s] 发送超时（%.1fs）", self.name, self.timeout)
            return False
        except Exception as exc:  # noqa: BLE001 - 单渠道异常不致命（FR-8.1）
            logger.error("[%s] 发送异常: %s: %s", self.name, type(exc).__name__, exc)
            return False
