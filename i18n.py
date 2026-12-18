"""告警模板与插件回复文案，按会话 locale 选择（zh-CN / en-US）。

模板使用 str.format 占位符。告警正文的可用占位符见 ALERT_FIELDS：
    event, target, time, reason, failures, action
命令回复一般无占位符，只有少数带 {arg}。
"""

DEFAULT_LOCALE = "zh-CN"

# 告警模板可用字段（供 README 与自检使用）。
ALERT_FIELDS = ("event", "target", "time", "reason", "failures", "action")

_MESSAGES: dict[str, dict[str, str]] = {
    "zh-CN": {
        # 模板化告警正文（WebUI 可编辑覆盖，见 main._render_template）
        "alert_offline": (
            "【QQ 端掉线告警】\n"
            "事件：{event}\n"
            "被监控端：{target}\n"
            "时间：{time}\n"
            "连续失败：{failures} 次\n"
            "最后错误：{reason}\n"
            "建议操作：{action}"
        ),
        "alert_recover": (
            "【QQ 端恢复通知】\n"
            "事件：{event}\n"
            "被监控端：{target}\n"
            "时间：{time}\n"
            "建议操作：{action}"
        ),
        "alert_title_offline": "QQ 看门狗：{target} 掉线",
        "alert_title_recover": "QQ 看门狗：{target} 已恢复",
        "action_offline": "请检查协议端进程与反向 WebSocket 连接，必要时重启协议端。",
        "action_recover": "无需操作，监控继续。",
        "event_offline": "下线",
        "event_recover": "恢复",
        "event_test": "测试告警",
        # 命令回复
        "cmd_status": (
            "QQ 看门狗状态\n"
            "启用：{enabled}\n"
            "被监控端：{target}\n"
            "当前状态：{state}\n"
            "连续失败/成功：{fail}/{ok}\n"
            "最近探活：{last_probe}\n"
            "最近告警：{last_alert}\n"
            "临时静默至：{muted_until}\n"
            "渠道健康：{channels}\n"
            "授权码指纹：{fp}"
        ),
        "cmd_probe": (
            "QQ 看门狗 · 即时探测\n"
            "结果：{result}\n"
            "判定方式：{method}\n"
            "耗时：{elapsed}s\n"
            "说明：{reason}\n"
            "当前状态：{state}  连续失败/成功：{fail}/{ok}\n"
            "被监控端：{target}  渠道：{channels}\n"
            "{note}"
        ),
        "cmd_probe_ok": "在线",
        "cmd_probe_fail": "离线（未能确认在线）",
        "cmd_probe_note": "本次仅诊断，不改变监控状态、不触发告警。",
        "cmd_bind_ok": "已将当前会话绑定为渠道 {channel} 的告警目标。",
        "cmd_bind_unknown": "未知渠道：{channel}。可用：{channels}",
        "cmd_test_start": "正在向 {channels} 发送测试告警…",
        "cmd_test_result": "测试告警结果：{result}",
        "cmd_test_no_channel": "没有可用的测试渠道，请先启用并绑定渠道。",
        "cmd_mute_ok": "已临时静默 {minutes} 分钟。",
        "cmd_mute_bad": "请提供有效的静默分钟数，例如 /wd_mute 30。",
        "cmd_on_ok": "监控已启用。",
        "cmd_off_ok": "监控已停用。",
        "cmd_admin_only": "该命令仅管理员可用。",
        "cmd_usage_bind": "用法：/wd_bind <channel>",
        "cmd_code_usage": "用法：/wd_code <值>（按 MD5 比对，不回显原值）",
        "cmd_code_stored": "已按 MD5 存放指纹：{fp}…（原值未保存、未回显）",
        "cmd_code_match": "匹配：输入值的 MD5 与已存指纹一致（{fp}…）",
        "cmd_code_mismatch": "不匹配：输入值的 MD5（{fp}…）与已存指纹（{stored}…）不同",
        "cmd_pending": "处理中…",
        "notifier_email_ok": "邮件",
        "notifier_webhook_ok": "Webhook",
        "notifier_platform_ok": "平台({platform})",
        "all_channels_failed": "所有渠道均发送失败",
        "delivered_by": "已送达：{channels}",
        "undelivered_saved": "告警未能送达，已本地记录。",
    },
    "en-US": {
        "alert_offline": (
            "[QQ Watchdog OFFLINE]\n"
            "Event: {event}\n"
            "Target: {target}\n"
            "Time: {time}\n"
            "Consecutive failures: {failures}\n"
            "Last error: {reason}\n"
            "Suggested action: {action}"
        ),
        "alert_recover": (
            "[QQ Watchdog RECOVERED]\n"
            "Event: {event}\n"
            "Target: {target}\n"
            "Time: {time}\n"
            "Suggested action: {action}"
        ),
        "alert_title_offline": "QQ Watchdog: {target} offline",
        "alert_title_recover": "QQ Watchdog: {target} recovered",
        "action_offline": "Check the protocol adapter process and reverse WebSocket, restart it if needed.",
        "action_recover": "No action needed; monitoring continues.",
        "event_offline": "offline",
        "event_recover": "recovered",
        "event_test": "test alert",
        "cmd_status": (
            "QQ Watchdog status\n"
            "Enabled: {enabled}\n"
            "Target: {target}\n"
            "State: {state}\n"
            "Fail/OK streak: {fail}/{ok}\n"
            "Last probe: {last_probe}\n"
            "Last alert: {last_alert}\n"
            "Muted until: {muted_until}\n"
            "Channels: {channels}\n"
            "Secret fingerprint: {fp}"
        ),
        "cmd_probe": (
            "QQ Watchdog · on-demand probe\n"
            "Result: {result}\n"
            "Method: {method}\n"
            "Elapsed: {elapsed}s\n"
            "Detail: {reason}\n"
            "State: {state}  Fail/OK streak: {fail}/{ok}\n"
            "Target: {target}  Channels: {channels}\n"
            "{note}"
        ),
        "cmd_probe_ok": "online",
        "cmd_probe_fail": "offline (could not confirm online)",
        "cmd_probe_note": "Diagnostic only; does not change state or trigger alerts.",
        "cmd_bind_ok": "Current session bound to channel {channel}.",
        "cmd_bind_unknown": "Unknown channel: {channel}. Available: {channels}",
        "cmd_test_start": "Sending test alert to: {channels}…",
        "cmd_test_result": "Test alert result: {result}",
        "cmd_test_no_channel": "No test channel available; enable and bind a channel first.",
        "cmd_mute_ok": "Muted for {minutes} minutes.",
        "cmd_mute_bad": "Provide valid minutes, e.g. /wd_mute 30.",
        "cmd_on_ok": "Monitoring enabled.",
        "cmd_off_ok": "Monitoring disabled.",
        "cmd_admin_only": "Admin only.",
        "cmd_usage_bind": "Usage: /wd_bind <channel>",
        "cmd_code_usage": "Usage: /wd_code <value> (compared by MD5; input is never echoed)",
        "cmd_code_stored": "MD5 fingerprint stored: {fp}… (raw value not saved or echoed)",
        "cmd_code_match": "Match: MD5 of input equals stored fingerprint ({fp}…)",
        "cmd_code_mismatch": "Mismatch: input MD5 ({fp}…) differs from stored ({stored}…)",
        "cmd_pending": "Working…",
        "notifier_email_ok": "Email",
        "notifier_webhook_ok": "Webhook",
        "notifier_platform_ok": "Platform({platform})",
        "all_channels_failed": "All channels failed",
        "delivered_by": "Delivered via: {channels}",
        "undelivered_saved": "Alert could not be delivered; saved locally.",
    },
}


# 探活判定方式的可读标签（与 probe.ProbeResult.method 对应）。
_PROBE_METHOD_LABELS: dict[str, dict[str, str]] = {
    "zh-CN": {
        "instance": "平台实例 get_status",
        "http": "HTTP /get_status",
        "heartbeat": "心跳兜底",
        "none": "无可用判定方式",
    },
    "en-US": {
        "instance": "platform get_status",
        "http": "HTTP /get_status",
        "heartbeat": "heartbeat",
        "none": "no method available",
    },
}


def probe_method_label(method: str, locale: str = DEFAULT_LOCALE) -> str:
    """把探活方式标识转成可读文案；未知值原样返回。"""
    labels = _PROBE_METHOD_LABELS.get(locale, _PROBE_METHOD_LABELS[DEFAULT_LOCALE])
    return labels.get(str(method), str(method))


def t(key: str, locale: str = DEFAULT_LOCALE, **params: object) -> str:
    """格式化本地化文案；缺失键回退到默认语言。

    Args:
        key: 文案键。
        locale: 会话语言，仅支持 zh-CN / en-US，其余回退默认语言。
        **params: str.format 占位符参数。

    Returns:
        格式化后的文案。
    """
    template = _MESSAGES.get(locale, {}).get(key)
    if template is None:
        template = _MESSAGES[DEFAULT_LOCALE].get(key, "")
    try:
        return template.format(**params)
    except (KeyError, IndexError, ValueError):
        # 模板被 WebUI 改成非法占位符时不应导致告警崩溃。
        return template
