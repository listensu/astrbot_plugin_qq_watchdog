"""通知渠道抽象接口（FR-4）。

所有渠道统一为 async send(title, text) -> bool：
    * 返回 True 表示送达，False 表示失败（由分发器决定是否降级/重试）。
    * 渠道内部不得抛出异常到分发器——异常应在渠道内捕获并转成 False + 日志，
      保证单点错误不致命（FR-8.1）。
"""

from __future__ import annotations

import abc


class BaseNotifier(abc.ABC):
    """通知渠道基类。"""

    def __init__(self, name: str) -> None:
        self.name = name

    @abc.abstractmethod
    async def send(self, title: str, text: str) -> bool:
        """发送一条告警。

        Args:
            title: 标题（邮件主题等）。
            text: 正文。

        Returns:
            是否送达。
        """

    def __repr__(self) -> str:
        return f"<{type(self).__name__} name={self.name!r}>"
