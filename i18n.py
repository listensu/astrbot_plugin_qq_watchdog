"""告警模板与插件回复文案，按会话 locale 选择（zh-CN / en-US）。

模板使用 str.format 占位符。告警正文的可用占位符见 ALERT_FIELDS：
    event, target, time, reason, failures, action
命令回复一般无占位符，只有少数带 {arg}。
"""

DEFAULT_LOCALE = "zh-CN"

# 告警模板可用字段（供 README 与自检使用）。
ALERT_FIELDS = ("event", "target", "time", "reason", "failures", "action", "duration")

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
        "alert_title_repeat": "QQ 看门狗：{target} 仍处于离线",
        "alert_title_escalate": "QQ 看门狗：{target} 持续离线（升级通知）",
        "event_escalate": "离线升级",
        "alert_escalate": (
            "【QQ 看门狗 · 离线升级通知】\n"
            "事件：{event}\n"
            "被监控端：{target}\n"
            "时间：{time}\n"
            "已持续离线：{duration}\n"
            "连续失败：{failures} 次\n"
            "最后错误：{reason}\n"
            "建议操作：{action}"
        ),
        "alert_title_agg_offline": "QQ 看门狗：{n} 个目标离线",
        "alert_agg_offline": (
            "【QQ 看门狗 · 多目标离线告警】\n"
            "时间：{time}\n"
            "{lines}\n"
            "建议操作：请检查相关协议端进程与连接，必要时重启。"
        ),
        "agg_line_offline": "- {target}（连续失败 {failures} 次，最后错误：{reason}）",
        "alert_title_agg_recover": "QQ 看门狗：{n} 个目标已恢复",
        "alert_agg_recover": (
            "【QQ 看门狗 · 多目标恢复通知】\n"
            "时间：{time}\n"
            "{lines}\n"
            "建议操作：无需操作，监控继续。"
        ),
        "agg_line_recover": "- {target} 已恢复在线",
        "action_offline": "请检查协议端进程与反向 WebSocket 连接，必要时重启协议端。",
        "action_recover": "无需操作，监控继续。",
        "event_offline": "下线",
        "event_recover": "恢复",
        "event_repeat": "持续离线",
        "event_test": "测试告警",
        "alert_repeat": (
            "【QQ 看门狗 · 持续离线提醒】\n"
            "事件：{event}\n"
            "被监控端：{target}\n"
            "时间：{time}\n"
            "已持续离线：{duration}\n"
            "连续失败：{failures} 次\n"
            "最后错误：{reason}\n"
            "建议操作：{action}"
        ),
        # 命令回复
        "cmd_status": (
            "QQ 看门狗状态\n"
            "启用：{enabled}\n"
            "被监控端：{target}\n"
            "当前状态：{state}\n"
            "目标状态：{targets}\n"
            "连续失败/成功：{fail}/{ok}\n"
            "最近探活：{last_probe}\n"
            "最近告警：{last_alert}\n"
            "今日掉线：{today_offline} 次（离线 {today_offline_time}）\n"
            "未送达告警：{undelivered} 条\n"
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
        "cmd_probe_unknown_target": "未知目标：{target}。可用目标：{targets}",
        "cmd_list_empty": "当前没有已加载的平台实例。",
        "cmd_list_header": "可用平台实例（watch_target={target} → 解析为 {resolved}）：",
        "cmd_list_line": "- {id}（适配器 {name}）{mark}",
        "cmd_list_current": "  ← 当前监控",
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
        "cmd_history_empty": "暂无掉线/恢复记录。",
        "cmd_history_header": "QQ 看门狗 · 最近事件（最多 {n} 条，最新在前）\n",
        "cmd_history_line": "{time}  {target}  {state}{duration}  [{method}] {reason}",
        "cmd_history_duration": "（离线 {duration}）",
        "state_online": "恢复在线",
        "state_offline": "掉线",
        "state_recovering": "恢复中",
        "state_suspect": "可疑",
        "cmd_stats_header": "QQ 看门狗 · 掉线统计\n",
        "cmd_stats_target": "【{target}】\n",
        "cmd_stats_today": "今日：掉线 {offline} 次，累计离线 {offline_time}\n",
        "cmd_stats_week": (
            "近 7 天：掉线 {offline} 次，累计离线 {offline_time}，"
            "最长单次 {max_offline}，平均恢复 {avg_recover}\n"
        ),
        "cmd_stats_last_offline": "最近掉线：{ts}\n",
        "cmd_stats_last_recover": "最近恢复：{ts}",
        "cmd_resend_none": "没有待补发的未送达告警。",
        "cmd_resend_no_channel": "当前没有可用的告警渠道，未送达告警仍保留在队列中（{pending} 条）。",
        "cmd_resend_result": "补发完成：成功 {delivered} 条，仍失败 {failed} 条，过期丢弃 {expired} 条；队列剩余 {pending} 条。",
        "cmd_report_header": "QQ 看门狗 · 可用率报告（近 {days} 天）\n",
        "cmd_report_uptime": "可用率：{uptime}%（离线 {offline_time}，统计 {days} 天）\n",
        "cmd_report_outage": "掉线：{offline} 次｜平均恢复 {mttr}｜平均无故障 {mtbf}｜最长离线 {max_offline}\n",
        "cmd_report_worst": "最差一天：{worst}\n",
        "cmd_report_worst_day": "{date}（掉线 {offline} 次，离线 {duration}）",
        "cmd_report_period_bad": "天数参数无效，用法：/wd_report [天数]（默认 7，最大 90）",
        "cmd_diag_header": "QQ 看门狗 · 诊断包（已脱敏）\n",
        "cmd_diag_target": "- 目标 {target}：解析实例 {resolved}，状态 {state}，失败/成功 {fail}/{ok}，最近探活 {last_probe}，确认={acked}，升级={escalated}，最后错误：{reason}\n",
        "cmd_diag_channels": "渠道：{channels}\n",
        "cmd_diag_breaker": "熔断：{breaker}\n",
        "cmd_diag_undelivered": "未送达队列：{n} 条\n",
        "cmd_diag_events": "最近事件：\n{events}",
        "cmd_diag_no_events": "（无）",
        "cmd_ack_ok": "已确认离线告警：{targets}（停止持续提醒与升级，恢复后自动清除）",
        "cmd_ack_none": "当前没有处于离线状态的目标需要确认。",
        "btn_label_ack": "确认",
        "btn_label_probe": "立即探测",
        "btn_label_mute": "静默1小时",
        "btn_fallback_text": "也可直接发指令：/看门狗确认 · /看门狗探测 · /看门狗静默 60",
        "btn_ack_done": "已确认：{target}",
        "btn_mute_done": "已静默 60 分钟。",
        "btn_probe_done": "探测 {target}：{result}（{elapsed}s，{reason}）",
        "btn_none": "无操作。",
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
        "alert_title_repeat": "QQ Watchdog: {target} still offline",
        "alert_title_escalate": "QQ Watchdog: {target} still offline (escalated)",
        "event_escalate": "offline escalation",
        "alert_escalate": (
            "[QQ Watchdog · OFFLINE ESCALATION]\n"
            "Event: {event}\n"
            "Target: {target}\n"
            "Time: {time}\n"
            "Offline for: {duration}\n"
            "Consecutive failures: {failures}\n"
            "Last error: {reason}\n"
            "Suggested action: {action}"
        ),
        "alert_title_agg_offline": "QQ Watchdog: {n} targets offline",
        "alert_agg_offline": (
            "[QQ Watchdog · MULTIPLE TARGETS OFFLINE]\n"
            "Time: {time}\n"
            "{lines}\n"
            "Suggested action: Check the protocol adapter processes and connections, restart if needed."
        ),
        "agg_line_offline": "- {target} (consecutive failures: {failures}, last error: {reason})",
        "alert_title_agg_recover": "QQ Watchdog: {n} targets recovered",
        "alert_agg_recover": (
            "[QQ Watchdog · MULTIPLE TARGETS RECOVERED]\n"
            "Time: {time}\n"
            "{lines}\n"
            "Suggested action: No action needed; monitoring continues."
        ),
        "agg_line_recover": "- {target} recovered",
        "action_offline": "Check the protocol adapter process and reverse WebSocket, restart it if needed.",
        "action_recover": "No action needed; monitoring continues.",
        "event_offline": "offline",
        "event_recover": "recovered",
        "event_repeat": "still offline",
        "event_test": "test alert",
        "alert_repeat": (
            "[QQ Watchdog · STILL OFFLINE]\n"
            "Event: {event}\n"
            "Target: {target}\n"
            "Time: {time}\n"
            "Offline for: {duration}\n"
            "Consecutive failures: {failures}\n"
            "Last error: {reason}\n"
            "Suggested action: {action}"
        ),
        "cmd_status": (
            "QQ Watchdog status\n"
            "Enabled: {enabled}\n"
            "Target: {target}\n"
            "State: {state}\n"
            "Targets: {targets}\n"
            "Fail/OK streak: {fail}/{ok}\n"
            "Last probe: {last_probe}\n"
            "Last alert: {last_alert}\n"
            "Offline today: {today_offline} (offline {today_offline_time})\n"
            "Undelivered alerts: {undelivered}\n"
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
        "cmd_probe_unknown_target": "Unknown target: {target}. Available: {targets}",
        "cmd_list_empty": "No platform instance loaded.",
        "cmd_list_header": "Available platform instances (watch_target={target} -> {resolved}):",
        "cmd_list_line": "- {id} (adapter {name}){mark}",
        "cmd_list_current": "  <- current",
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
        "cmd_history_empty": "No offline/recovery events yet.",
        "cmd_history_header": "QQ Watchdog · recent events (up to {n}, newest first)\n",
        "cmd_history_line": "{time}  {target}  {state}{duration}  [{method}] {reason}",
        "cmd_history_duration": " (offline {duration})",
        "state_online": "recovered",
        "state_offline": "offline",
        "state_recovering": "recovering",
        "state_suspect": "suspect",
        "cmd_stats_header": "QQ Watchdog · outage stats\n",
        "cmd_stats_target": "[{target}]\n",
        "cmd_stats_today": "Today: {offline} offline event(s), total offline {offline_time}\n",
        "cmd_stats_week": (
            "Last 7 days: {offline} offline event(s), total offline {offline_time}, "
            "longest {max_offline}, avg recovery {avg_recover}\n"
        ),
        "cmd_stats_last_offline": "Last offline: {ts}\n",
        "cmd_stats_last_recover": "Last recovery: {ts}",
        "cmd_resend_none": "No undelivered alerts to resend.",
        "cmd_resend_no_channel": "No alert channel available; {pending} undelivered alert(s) kept in queue.",
        "cmd_resend_result": "Resend finished: {delivered} delivered, {failed} failed, {expired} expired; {pending} left in queue.",
        "cmd_report_header": "QQ Watchdog · Availability report (last {days} days)\n",
        "cmd_report_uptime": "Uptime: {uptime}% (offline {offline_time} of {days} days)\n",
        "cmd_report_outage": "Outages: {offline} | avg recovery {mttr} | avg uptime {mtbf} | longest {max_offline}\n",
        "cmd_report_worst": "Worst day: {worst}\n",
        "cmd_report_worst_day": "{date} ({offline} outage(s), offline {duration})",
        "cmd_report_period_bad": "Invalid days; usage: /wd_report [days] (default 7, max 90)",
        "cmd_diag_header": "QQ Watchdog · Diagnostics (sanitized)\n",
        "cmd_diag_target": "- Target {target}: resolved instance {resolved}, state {state}, fail/ok {fail}/{ok}, last probe {last_probe}, acked={acked}, escalated={escalated}, last error: {reason}\n",
        "cmd_diag_channels": "Channels: {channels}\n",
        "cmd_diag_breaker": "Breaker: {breaker}\n",
        "cmd_diag_undelivered": "Undelivered queue: {n}\n",
        "cmd_diag_events": "Recent events://n{events}",
        "cmd_diag_no_events": "(none)",
        "cmd_ack_ok": "Acknowledged offline alert(s): {targets} (reminders and escalation stopped; auto-cleared on recovery)",
        "cmd_ack_none": "No offline target needs acknowledgement.",
        "btn_label_ack": "Acknowledge",
        "btn_label_probe": "Probe now",
        "btn_label_mute": "Mute 1h",
        "btn_fallback_text": "Or use commands: /wd_ack · /wd_probe · /wd_mute 60",
        "btn_ack_done": "Acknowledged: {target}",
        "btn_mute_done": "Muted for 60 minutes.",
        "btn_probe_done": "Probe {target}: {result} ({elapsed}s, {reason})",
        "btn_none": "No action.",
    },
}


# 探活判定方式的可读标签（与 probe.ProbeResult.method 对应）。
_PROBE_METHOD_LABELS: dict[str, dict[str, str]] = {
    "zh-CN": {
        "instance": "平台实例 get_status",
        "http": "HTTP /get_status",
        "heartbeat": "心跳兜底",
        "login": "账号登录态",
        "group": "群活跃度",
        "none": "无可用判定方式",
    },
    "en-US": {
        "instance": "platform get_status",
        "http": "HTTP /get_status",
        "heartbeat": "heartbeat",
        "login": "account login info",
        "group": "group activity",
        "none": "no method available",
    },
}


def probe_method_label(method: str, locale: str = DEFAULT_LOCALE) -> str:
    """把探活方式标识转成可读文案；未知值原样返回。"""
    labels = _PROBE_METHOD_LABELS.get(locale, _PROBE_METHOD_LABELS[DEFAULT_LOCALE])
    return labels.get(str(method), str(method))


def format_duration(seconds: float | int, locale: str = DEFAULT_LOCALE) -> str:
    """把秒数格式化为可读时长（中文 / English）。"""
    total = max(0, int(round(float(seconds or 0))))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if locale == "en-US":
        if hours:
            return f"{hours}h {minutes}m"
        if minutes:
            return f"{minutes}m {secs}s"
        return f"{secs}s"
    if hours:
        return f"{hours} 小时 {minutes} 分钟"
    if minutes:
        return f"{minutes} 分钟 {secs} 秒"
    return f"{secs} 秒"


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
