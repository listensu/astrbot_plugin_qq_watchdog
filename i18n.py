"""告警模板与插件回复文案，按会话 locale 选择（zh-CN / en-US）。

模板使用 str.format 占位符。告警正文的可用占位符见 ALERT_FIELDS：
    event, target, time, reason, failures, action, duration,
    flap_count, flap_window, level, cause
聚合告警模板可用字段见 AGGREGATE_FIELDS：time, lines, n, event
命令回复一般无占位符，只有少数带 {arg}。
"""

import string

DEFAULT_LOCALE = "zh-CN"

# 告警模板可用字段（供 README 与自检使用）。
ALERT_FIELDS = (
    "event",
    "target",
    "time",
    "reason",
    "failures",
    "action",
    "duration",
    "flap_count",
    "flap_window",
    "level",
    "cause",
)
# 多目标聚合模板可用字段。
AGGREGATE_FIELDS = ("time", "lines", "n", "event")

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
            "原因判定：{cause}\n"
            "建议操作：{action}"
        ),
        "alert_recover": (
            "【QQ 端恢复通知】\n"
            "事件：{event}\n"
            "被监控端：{target}\n"
            "时间：{time}\n"
            "建议操作：{action}"
        ),
        "alert_title_offline": "看门狗：{target} 掉线",
        "alert_title_recover": "看门狗：{target} 已恢复",
        "alert_title_repeat": "看门狗：{target} 仍处于离线",
        "alert_title_escalate": "看门狗：{target} 持续离线（升级通知）",
        "event_escalate": "离线升级",
        "alert_escalate": (
            "【看门狗 · 离线升级通知】\n"
            "事件：{event}\n"
            "被监控端：{target}\n"
            "时间：{time}\n"
            "已持续离线：{duration}\n"
            "连续失败：{failures} 次\n"
            "最后错误：{reason}\n"
            "原因判定：{cause}\n"
            "建议操作：{action}"
        ),
        "alert_title_agg_offline": "看门狗：{n} 个目标离线",
        "alert_agg_offline": (
            "【看门狗 · 多目标离线告警】\n"
            "时间：{time}\n"
            "{lines}\n"
            "建议操作：请检查相关协议端进程与连接，必要时重启。"
        ),
        "agg_line_offline": (
            "- {target}（连续失败 {failures} 次，最后错误：{reason}；原因：{cause}）"
        ),
        "alert_title_agg_recover": "看门狗：{n} 个目标已恢复",
        "alert_agg_recover": (
            "【看门狗 · 多目标恢复通知】\n"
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
            "【看门狗 · 持续离线提醒】\n"
            "事件：{event}\n"
            "被监控端：{target}\n"
            "时间：{time}\n"
            "已持续离线：{duration}\n"
            "连续失败：{failures} 次\n"
            "最后错误：{reason}\n"
            "原因判定：{cause}\n"
            "建议操作：{action}"
        ),
        "cause_target_only": "被监控端/适配器异常（本机外网可达）",
        "cause_host_network": "本机网络不可达（外网探测失败）",
        "cause_unknown": "未判定",
        "cause_disabled": "未判定（外网连通性检测未启用）",
        # 命令回复
        "cmd_status": (
            "看门狗状态\n"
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
            "看门狗 · 即时探测\n"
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
        "cmd_sys_unavailable": "服务器状态暂不可用：{reason}",
        "cmd_sys_header": "🐕 看门狗监控 · 服务器状态\n",
        "cmd_sys_host": "主机：{hostname}（{platform}）· 已运行 {uptime}\n",
        "cmd_sys_cpu": "CPU：{percent}%（{count} 核）{load}\n",
        "cmd_sys_load": " · 负载 {l1} / {l5} / {l15}",
        "cmd_sys_mem": "内存：{used} / {total}（{percent}%）\n",
        "cmd_sys_disk": "磁盘（数据分区）：{used} / {total}（{percent}%）\n",
        "cmd_sys_disk_na": "磁盘：不可用\n",
        "cmd_sys_net": (
            "网络：↑ {sent_rate} / ↓ {recv_rate}"
            "（累计 ↑ {sent_total} / ↓ {recv_total}）\n"
        ),
        "cmd_sys_proc": (
            "AstrBot 进程：PID {pid} · CPU {cpu}%（占整机）"
            "· 内存 {rss}（{mem_percent}%）· 线程 {threads} · 运行 {uptime}\n"
        ),
        "cmd_sys_data": "插件数据目录：{size}\n",
        "chk_balance_bad": "自定义余额源配置有误：{detail}",
        "cmd_balance_header": "🐕 看门狗监控 · 模型余额",
        "cmd_balance_disabled": "模型余额查询未启用（可在设置中开启 balance_enable）。",
        "cmd_balance_empty": "未在 AstrBot 中发现已配置的大模型提供商（也未配置 balance_custom）。",
        "cmd_balance_line": "- {name}：{amount}",
        "cmd_balance_key_name": "{name}（Key {hint}）",
        "cmd_balance_error": "- {name}：查询失败（{error}）",
        "cmd_balance_unsupported": "- {name}：暂不支持自动查询（可在设置 balance_custom 中自定义余额接口）",
        "cmd_balance_config_error": "- 自定义余额源配置有误：{error}",
        "cmd_balance_updated": "更新时间：{time}",
        "cmd_balance_threshold": "余额告警阈值：{threshold}",
        "cmd_balance_no_amount": "无可展示金额",
        "balance_low_mark": " ⚠️低于阈值",
        "balance_detail_cash": "现金 {value}",
        "balance_detail_gift": "赠金 {value}",
        "balance_detail_frozen": "冻结 {value}",
        "balance_detail_credit": "可用授信 {value}",
        "balance_detail_spent": "（总额 {limit}，已用 {spent}）",
        "balance_alert_title": "看门狗：模型余额不足（{name}）",
        "balance_alert_body": (
            "【看门狗 · 模型余额不足】\n"
            "模型提供商：{name}\n"
            "当前余额：{amount}\n"
            "告警阈值：{threshold}\n"
            "时间：{time}\n"
            "建议操作：请及时为 {name} 充值，避免对话服务中断。"
        ),
        "cmd_help": (
            "🐕 看门狗监控 · 命令帮助\n"
            "\n"
            "【查看】\n"
            "/wd_status · 运行状态\n"
            "/wd_sys · 服务器状态\n"
            "/wd_balance · 模型余额\n"
            "/wd_usage [范围] · 词元用量\n"
            "/wd_probe [目标] · 立即探活\n"
            "/wd_list · 平台实例\n"
            "/wd_stats · 掉线统计\n"
            "/wd_report [天数] · 可用率报告\n"
            "/wd_history [条数] · 最近事件\n"
            "/wd_diag · 诊断包\n"
            "/wd_check · 配置自检\n"
            "/wd_export · 导出脱敏数据\n"
            "\n"
            "【操作】\n"
            "/wd_test [渠道] · 发送测试告警\n"
            "/wd_bind <渠道> · 绑定当前会话\n"
            "/wd_mute <分钟> · 临时静默\n"
            "/wd_ack [目标|all] · 确认离线\n"
            "/wd_resend · 补发未送达告警\n"
            "/wd_code <值> · 记录/比对指纹\n"
            "/wd_on / /wd_off · 启用/停用监控\n"
            "/wd_help · 本帮助\n"
            "\n"
            "【中文别名】把 /wd_ 换成 /看门狗：\n"
            "/看门狗状态 /看门狗系统 /看门狗余额 /词元用量 /看门狗探测\n"
            "/看门狗列表 /看门狗统计 /看门狗报告\n"
            "/看门狗历史 /看门狗诊断 /看门狗检查\n"
            "/看门狗导出 /看门狗测试 /看门狗绑定\n"
            "/看门狗静默 /看门狗确认 /看门狗补发\n"
            "/看门狗指纹 /看门狗开启 /看门狗关闭\n"
            "/看门狗帮助"
        ),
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
        "cmd_history_header": "看门狗 · 最近事件（最多 {n} 条，最新在前）\n",
        "cmd_history_line": "{time}  {target}  {state}{duration}  [{method}] {reason}",
        "cmd_history_duration": "（离线 {duration}）",
        "state_online": "恢复在线",
        "state_offline": "掉线",
        "state_recovering": "恢复中",
        "state_suspect": "可疑",
        "cmd_stats_header": "看门狗 · 掉线统计\n",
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
        "cmd_report_header": "看门狗 · 可用率报告（近 {days} 天）\n",
        "cmd_report_uptime": "可用率：{uptime}%（离线 {offline_time}，统计 {days} 天）\n",
        "cmd_report_outage": "掉线：{offline} 次｜平均恢复 {mttr}｜平均无故障 {mtbf}｜最长离线 {max_offline}\n",
        "cmd_report_worst": "最差一天：{worst}\n",
        "cmd_report_worst_day": "{date}（掉线 {offline} 次，离线 {duration}）",
        "cmd_report_period_bad": "天数参数无效，用法：/wd_report [天数]（默认 7，最大 90）",
        "cmd_diag_header": "看门狗 · 诊断包（已脱敏）\n",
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
        "alert_title_flap": "看门狗：{target} 反复掉线（抖动）",
        "event_flap": "抖动",
        "alert_flap": (
            "【看门狗 · 抖动告警】\n"
            "事件：{event}\n"
            "被监控端：{target}\n"
            "时间：{time}\n"
            "抖动窗口内掉线：{flap_count} 次（窗口 {flap_window}）\n"
            "连续失败：{failures} 次\n"
            "最后错误：{reason}\n"
            "原因判定：{cause}\n"
            "建议操作：{action}"
        ),
        "daily_title": "看门狗 · 每日摘要（{date}）",
        "cmd_daily_line": "- {target}：昨日可用率 {uptime}%，掉线 {offline} 次，离线 {offline_time}\n",
        "cmd_daily_week": "  近 7 天可用率 {uptime}%，掉线 {offline} 次\n",
        "weekly_title": "看门狗 · 周报（{date}）",
        "cmd_weekly_line": "- {target}：近 7 天可用率 {uptime7}%，掉线 {offline7} 次，离线 {offline_time7}；近 30 天可用率 {uptime30}%\n",
        "cmd_weekly_none": "暂无监控统计数据。\n",
        "alert_title_group_gone": "看门狗：机器人被移出群 {group}",
        "alert_group_gone": (
            "【看门狗 · 群事件告警】\n"
            "事件：机器人被移出群或群已解散\n"
            "群号：{group}\n"
            "时间：{time}\n"
            "建议操作：确认该群是否仍存在、机器人是否需要重新邀请。"
        ),
        "alert_title_group_back": "看门狗：机器人已回到群 {group}",
        "alert_group_back": (
            "【看门狗 · 群事件恢复】\n"
            "事件：机器人重新出现在群列表\n"
            "群号：{group}\n"
            "时间：{time}"
        ),
        "alert_title_muted": "看门狗：机器人在群 {group} 被禁言",
        "alert_muted": (
            "【看门狗 · 禁言告警】\n"
            "事件：机器人在关注群被禁言\n"
            "群号：{group}\n"
            "预计解除：{until}\n"
            "时间：{time}\n"
            "建议操作：联系群管理员解除禁言。"
        ),
        "alert_title_unmuted": "看门狗：群 {group} 禁言已解除",
        "alert_unmuted": ("【看门狗 · 禁言解除】\n群号：{group}\n时间：{time}"),
        "cmd_check_ok": "配置自检通过：未发现问题。",
        "cmd_check_header": "看门狗 · 配置自检\n发现 {n} 个问题：\n",
        "chk_no_channel": "未启用任何可用的告警渠道（告警将无法送达）",
        "chk_target_unresolved": "监控目标 '{target}' 未匹配到平台实例（可用 /wd_list 查看）",
        "chk_service_bad": "service_targets 项无效：{detail}",
        "chk_template_unknown": "模板 {field} 含未知占位符：{names}",
        "chk_escalate_bad": "escalate_stages 项无效：{detail}",
        "chk_daily_time_bad": "daily_summary_time 应为 HH:MM，当前：{value}",
        "chk_weekly_time_bad": "weekly_summary_time 应为 HH:MM，当前：{value}",
        "chk_usage_daily_time_bad": "usage_daily_time 应为 HH:MM，当前：{value}",
        "chk_usage_weekly_time_bad": "usage_weekly_time 应为 HH:MM，当前：{value}",
        "cmd_usage_header": "🐕 看门狗监控 · Token 用量（{label}）",
        "cmd_usage_disabled": "Token 用量统计未启用（可在设置中开启 usage_enable）。",
        "cmd_usage_empty": "该时间段暂无 Token 用量记录。",
        "cmd_usage_error": "读取 Token 用量失败：{error}",
        "cmd_usage_bad_range": "未知范围：{value}（可选 today / yesterday / 7d）",
        "cmd_usage_total": "合计：{total} tokens · 调用 {calls} 次（成功 {success}）",
        "cmd_usage_breakdown": "输入 {input}（未缓存 {other} / 缓存 {cached}，命中率 {rate}）· 输出 {output}",
        "cmd_usage_by_model": "按模型：",
        "cmd_usage_by_session": "按会话（Top {limit}）：",
        "cmd_usage_by_plugin": "按插件（Top {limit}）：",
        "cmd_usage_item": "- {name}：{tokens} tokens · {calls} 次",
        "cmd_usage_updated": "更新时间：{time}",
        "usage_range_today": "今日",
        "usage_range_yesterday": "昨日",
        "usage_range_7d": "近 7 天",
        "usage_unknown_model": "未知模型",
        "usage_unknown_session": "未知会话",
        "usage_main_flow": "主流程",
        "usage_push_daily_title": "看门狗 · Token 用量日报（{date}）",
        "usage_push_weekly_title": "看门狗 · Token 用量周报（{date}）",
        "usage_push_yesterday": "昨日（{date}）：{total} tokens · 调用 {calls} 次（成功 {success}）",
        "usage_push_week": "近 7 天（{start} ~ {end}）：{total} tokens · 调用 {calls} 次（成功 {success}）",
        "usage_push_avg": "近 7 天日均：{avg} tokens",
        "chk_quiet_bad": "quiet_hours 格式无效：{value}",
        "chk_maintenance_bad": "maintenance_windows 格式无效：{value}",
        "chk_channel": "渠道配置：{detail}",
        "chk_qq_no_umo": "平台会话渠道已启用但未绑定会话：请在 QQ 官方机器人会话中发送 /wd_bind qq_official，或填写 platform_umo",
        "chk_qq_umo_bad": "平台会话 UMO 格式无效：{umo}（应为 platform:message_type:session_id）",
        "chk_qq_instance_missing": "未找到 UMO 平台 '{platform}' 对应的平台实例（请用 /wd_list 查看并检查 platform_umo / 绑定）",
        "chk_qq_group_scene": "QQ 官方群会话 {umo} 未就绪（scene={scene}，已缓存 msg_id：{has_msg_id}）；群主动推送可能被适配器跳过，请先在该群让机器人收到一条消息，再用 /wd_test platform 验证",
        "chk_yes": "是",
        "chk_no": "否",
        "cmd_export_ok": "已导出备份：{path}（{size} 字节，{targets} 个目标，{events} 条事件，已脱敏）",
        "cmd_export_fail": "导出失败：{reason}",
    },
    "en-US": {
        "alert_offline": (
            "[Watchdog OFFLINE]\n"
            "Event: {event}\n"
            "Target: {target}\n"
            "Time: {time}\n"
            "Consecutive failures: {failures}\n"
            "Last error: {reason}\n"
            "Cause: {cause}\n"
            "Suggested action: {action}"
        ),
        "alert_recover": (
            "[Watchdog RECOVERED]\n"
            "Event: {event}\n"
            "Target: {target}\n"
            "Time: {time}\n"
            "Suggested action: {action}"
        ),
        "alert_title_offline": "Watchdog: {target} offline",
        "alert_title_recover": "Watchdog: {target} recovered",
        "alert_title_repeat": "Watchdog: {target} still offline",
        "alert_title_escalate": "Watchdog: {target} still offline (escalated)",
        "event_escalate": "offline escalation",
        "alert_escalate": (
            "[Watchdog · OFFLINE ESCALATION]\n"
            "Event: {event}\n"
            "Target: {target}\n"
            "Time: {time}\n"
            "Offline for: {duration}\n"
            "Consecutive failures: {failures}\n"
            "Last error: {reason}\n"
            "Cause: {cause}\n"
            "Suggested action: {action}"
        ),
        "alert_title_agg_offline": "Watchdog: {n} targets offline",
        "alert_agg_offline": (
            "[Watchdog · MULTIPLE TARGETS OFFLINE]\n"
            "Time: {time}\n"
            "{lines}\n"
            "Suggested action: Check the protocol adapter processes and connections, restart if needed."
        ),
        "agg_line_offline": (
            "- {target} (consecutive failures: {failures}, last error: {reason}; cause: {cause})"
        ),
        "alert_title_agg_recover": "Watchdog: {n} targets recovered",
        "alert_agg_recover": (
            "[Watchdog · MULTIPLE TARGETS RECOVERED]\n"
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
            "[Watchdog · STILL OFFLINE]\n"
            "Event: {event}\n"
            "Target: {target}\n"
            "Time: {time}\n"
            "Offline for: {duration}\n"
            "Consecutive failures: {failures}\n"
            "Last error: {reason}\n"
            "Cause: {cause}\n"
            "Suggested action: {action}"
        ),
        "cause_target_only": "Target/adapter offline (host network reachable)",
        "cause_host_network": "Host network unreachable (external probe failed)",
        "cause_unknown": "undetermined",
        "cause_disabled": "undetermined (external connectivity check disabled)",
        "cmd_status": (
            "Watchdog status\n"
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
            "Watchdog · on-demand probe\n"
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
        "cmd_sys_unavailable": "Server status unavailable: {reason}",
        "cmd_sys_header": "🐕 Watchdog · Server status\n",
        "cmd_sys_host": "Host: {hostname} ({platform}) · uptime {uptime}\n",
        "cmd_sys_cpu": "CPU: {percent}% ({count} cores){load}\n",
        "cmd_sys_load": " · load {l1} / {l5} / {l15}",
        "cmd_sys_mem": "Memory: {used} / {total} ({percent}%)\n",
        "cmd_sys_disk": "Disk (data partition): {used} / {total} ({percent}%)\n",
        "cmd_sys_disk_na": "Disk: unavailable\n",
        "cmd_sys_net": (
            "Network: ↑ {sent_rate} / ↓ {recv_rate}"
            " (total ↑ {sent_total} / ↓ {recv_total})\n"
        ),
        "cmd_sys_proc": (
            "AstrBot process: PID {pid} · CPU {cpu}% (of host)"
            " · mem {rss} ({mem_percent}%) · threads {threads} · uptime {uptime}\n"
        ),
        "cmd_sys_data": "Plugin data dir: {size}\n",
        "chk_balance_bad": "Invalid balance_custom entry: {detail}",
        "cmd_balance_header": "🐕 Watchdog · Model balance",
        "cmd_balance_disabled": "Model balance is disabled (enable balance_enable in settings).",
        "cmd_balance_empty": "No configured model providers found in AstrBot (and no balance_custom).",
        "cmd_balance_line": "- {name}: {amount}",
        "cmd_balance_key_name": "{name} (Key {hint})",
        "cmd_balance_error": "- {name}: query failed ({error})",
        "cmd_balance_unsupported": "- {name}: automatic query not supported (configure a balance endpoint in balance_custom)",
        "cmd_balance_config_error": "- Invalid balance_custom entry: {error}",
        "cmd_balance_updated": "Updated: {time}",
        "cmd_balance_threshold": "Balance alert threshold: {threshold}",
        "cmd_balance_no_amount": "no amount to show",
        "balance_low_mark": " ⚠️below threshold",
        "balance_detail_cash": "cash {value}",
        "balance_detail_gift": "gift {value}",
        "balance_detail_frozen": "frozen {value}",
        "balance_detail_credit": "credit {value}",
        "balance_detail_spent": " (limit {limit}, used {spent})",
        "balance_alert_title": "Watchdog: low model balance ({name})",
        "balance_alert_body": (
            "[Watchdog · Low model balance]\n"
            "Provider: {name}\n"
            "Current balance: {amount}\n"
            "Threshold: {threshold}\n"
            "Time: {time}\n"
            "Suggested action: top up {name} to avoid service interruption."
        ),
        "cmd_help": (
            "🐕 Watchdog · Command help\n"
            "\n"
            "[View]\n"
            "/wd_status · Runtime status\n"
            "/wd_sys · Server status\n"
            "/wd_balance · Model balance\n"
            "/wd_usage [range] · Token usage\n"
            "/wd_probe [target] · Probe now\n"
            "/wd_list · Platform instances\n"
            "/wd_stats · Outage stats\n"
            "/wd_report [days] · Availability report\n"
            "/wd_history [n] · Recent events\n"
            "/wd_diag · Diagnostics\n"
            "/wd_check · Config self-check\n"
            "/wd_export · Export sanitized data\n"
            "\n"
            "[Actions]\n"
            "/wd_test [channel] · Send test alert\n"
            "/wd_bind <channel> · Bind this session\n"
            "/wd_mute <minutes> · Mute alerts\n"
            "/wd_ack [target|all] · Acknowledge offline\n"
            "/wd_resend · Resend undelivered alerts\n"
            "/wd_code <value> · Store/compare fingerprint\n"
            "/wd_on / /wd_off · Enable/disable monitoring\n"
            "/wd_help · This help\n"
            "\n"
            "[Chinese aliases] replace /wd_ with /看门狗:\n"
            "/看门狗状态 /看门狗系统 /看门狗余额 /词元用量 /看门狗探测\n"
            "/看门狗列表 /看门狗统计 /看门狗报告\n"
            "/看门狗历史 /看门狗诊断 /看门狗检查\n"
            "/看门狗导出 /看门狗测试 /看门狗绑定\n"
            "/看门狗静默 /看门狗确认 /看门狗补发\n"
            "/看门狗指纹 /看门狗开启 /看门狗关闭\n"
            "/看门狗帮助"
        ),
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
        "cmd_history_header": "Watchdog · recent events (up to {n}, newest first)\n",
        "cmd_history_line": "{time}  {target}  {state}{duration}  [{method}] {reason}",
        "cmd_history_duration": " (offline {duration})",
        "state_online": "recovered",
        "state_offline": "offline",
        "state_recovering": "recovering",
        "state_suspect": "suspect",
        "cmd_stats_header": "Watchdog · outage stats\n",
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
        "cmd_report_header": "Watchdog · Availability report (last {days} days)\n",
        "cmd_report_uptime": "Uptime: {uptime}% (offline {offline_time} of {days} days)\n",
        "cmd_report_outage": "Outages: {offline} | avg recovery {mttr} | avg uptime {mtbf} | longest {max_offline}\n",
        "cmd_report_worst": "Worst day: {worst}\n",
        "cmd_report_worst_day": "{date} ({offline} outage(s), offline {duration})",
        "cmd_report_period_bad": "Invalid days; usage: /wd_report [days] (default 7, max 90)",
        "cmd_diag_header": "Watchdog · Diagnostics (sanitized)\n",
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
        "alert_title_flap": "Watchdog: {target} flapping (repeated offline)",
        "event_flap": "flapping",
        "alert_flap": (
            "[Watchdog · FLAPPING]\n"
            "Event: {event}\n"
            "Target: {target}\n"
            "Time: {time}\n"
            "Offline events in window: {flap_count} (window {flap_window})\n"
            "Consecutive failures: {failures}\n"
            "Last error: {reason}\n"
            "Cause: {cause}\n"
            "Suggested action: {action}"
        ),
        "daily_title": "Watchdog · Daily summary ({date})",
        "cmd_daily_line": "- {target}: yesterday uptime {uptime}%, {offline} outage(s), offline {offline_time}\n",
        "cmd_daily_week": "  last 7 days uptime {uptime}%, {offline} outage(s)\n",
        "weekly_title": "Watchdog · Weekly report ({date})",
        "cmd_weekly_line": "- {target}: 7-day uptime {uptime7}%, {offline7} outage(s), offline {offline_time7}; 30-day uptime {uptime30}%\n",
        "cmd_weekly_none": "No monitoring statistics yet.\n",
        "alert_title_group_gone": "Watchdog: bot removed from group {group}",
        "alert_group_gone": (
            "[Watchdog · GROUP EVENT]\n"
            "Event: bot was removed from the group or the group was dissolved\n"
            "Group: {group}\n"
            "Time: {time}\n"
            "Suggested action: check whether the group still exists and re-invite the bot if needed."
        ),
        "alert_title_group_back": "Watchdog: bot back in group {group}",
        "alert_group_back": (
            "[Watchdog · GROUP EVENT RECOVERED]\n"
            "Event: bot appears in the group list again\n"
            "Group: {group}\n"
            "Time: {time}"
        ),
        "alert_title_muted": "Watchdog: bot muted in group {group}",
        "alert_muted": (
            "[Watchdog · MUTED]\n"
            "Event: bot was muted in a watched group\n"
            "Group: {group}\n"
            "Muted until: {until}\n"
            "Time: {time}\n"
            "Suggested action: ask a group admin to lift the mute."
        ),
        "alert_title_unmuted": "Watchdog: mute lifted in group {group}",
        "alert_unmuted": ("[Watchdog · MUTE LIFTED]\nGroup: {group}\nTime: {time}"),
        "cmd_check_ok": "Config check passed: no issues found.",
        "cmd_check_header": "Watchdog · Config check\n{n} issue(s) found://n",
        "chk_no_channel": "No alert channel is enabled (alerts cannot be delivered)",
        "chk_target_unresolved": "Watch target '{target}' matches no platform instance (use /wd_list)",
        "chk_service_bad": "Invalid service_targets item: {detail}",
        "chk_template_unknown": "Template {field} has unknown placeholders: {names}",
        "chk_escalate_bad": "Invalid escalate_stages item: {detail}",
        "chk_daily_time_bad": "daily_summary_time must be HH:MM, got: {value}",
        "chk_weekly_time_bad": "weekly_summary_time must be HH:MM, got: {value}",
        "chk_usage_daily_time_bad": "usage_daily_time must be HH:MM, got: {value}",
        "chk_usage_weekly_time_bad": "usage_weekly_time must be HH:MM, got: {value}",
        "cmd_usage_header": "🐕 Watchdog · Token usage ({label})",
        "cmd_usage_disabled": "Token usage stats are disabled (enable usage_enable in settings).",
        "cmd_usage_empty": "No token usage in this period.",
        "cmd_usage_error": "Failed to read token usage: {error}",
        "cmd_usage_bad_range": "Unknown range: {value} (available: today / yesterday / 7d)",
        "cmd_usage_total": "Total: {total} tokens · {calls} calls ({success} succeeded)",
        "cmd_usage_breakdown": "Input {input} (uncached {other} / cached {cached}, hit rate {rate}) · Output {output}",
        "cmd_usage_by_model": "By model:",
        "cmd_usage_by_session": "By session (Top {limit}):",
        "cmd_usage_by_plugin": "By plugin (Top {limit}):",
        "cmd_usage_item": "- {name}: {tokens} tokens · {calls} calls",
        "cmd_usage_updated": "Updated: {time}",
        "usage_range_today": "today",
        "usage_range_yesterday": "yesterday",
        "usage_range_7d": "last 7 days",
        "usage_unknown_model": "unknown model",
        "usage_unknown_session": "unknown session",
        "usage_main_flow": "main flow",
        "usage_push_daily_title": "Watchdog · Token usage daily report ({date})",
        "usage_push_weekly_title": "Watchdog · Token usage weekly report ({date})",
        "usage_push_yesterday": "Yesterday ({date}): {total} tokens · {calls} calls ({success} succeeded)",
        "usage_push_week": "Last 7 days ({start} ~ {end}): {total} tokens · {calls} calls ({success} succeeded)",
        "usage_push_avg": "Last 7 days daily average: {avg} tokens",
        "chk_quiet_bad": "Invalid quiet_hours: {value}",
        "chk_maintenance_bad": "Invalid maintenance_windows: {value}",
        "chk_channel": "Channel config: {detail}",
        "chk_qq_no_umo": "Platform channel is enabled but no session is bound: send /wd_bind qq_official in a QQ Official bot chat or set platform_umo",
        "chk_qq_umo_bad": "Invalid platform session UMO: {umo} (expected platform:message_type:session_id)",
        "chk_qq_instance_missing": "No platform instance matches UMO platform '{platform}' (use /wd_list and check platform_umo / binding)",
        "chk_qq_group_scene": "QQ Official group session {umo} is not ready (scene={scene}, cached msg_id: {has_msg_id}); proactive push may be skipped by the adapter. Send a message to the bot in that group first, then verify with /wd_test platform",
        "chk_yes": "yes",
        "chk_no": "no",
        "cmd_export_ok": "Exported backup: {path} ({size} bytes, {targets} target(s), {events} event(s), sanitized)",
        "cmd_export_fail": "Export failed: {reason}",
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
        "http_check": "HTTP 健康检查",
        "tcp_check": "TCP 端口探测",
        "none": "无可用判定方式",
    },
    "en-US": {
        "instance": "platform get_status",
        "http": "HTTP /get_status",
        "heartbeat": "heartbeat",
        "login": "account login info",
        "group": "group activity",
        "http_check": "HTTP health check",
        "tcp_check": "TCP port check",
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


def unknown_template_fields(
    template: str, allowed: tuple[str, ...] = ALERT_FIELDS
) -> list[str]:
    """返回模板中不在 allowed 内的占位符字段名（用于配置自检）。

    模板语法错误（不配对的花括号）返回 ``["<invalid>"]``。
    """
    names: list[str] = []
    if not template:
        return names
    try:
        for _literal, field, _spec, _conv in string.Formatter().parse(template):
            if field is None:
                continue
            root = field.split(".", 1)[0].split("[", 1)[0].strip()
            if not root or root.isdigit():
                continue
            if root not in allowed and root not in names:
                names.append(root)
    except ValueError:
        return ["<invalid>"]
    return names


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
