(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const esc = (value) => String(value == null ? "" : value).replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
  }[ch]));
  // 看板文案英文词典：key 为源码中的中文原文/片段，英文模式由 T() 查表替换。
  // 修改或新增界面文案时同步维护此处（tests/test_view_i18n.py 会校验覆盖率）。
  const EN_TEXT = {
  "在线": "Online",
  "离线": "Offline",
  "可疑": "Suspicious",
  "恢复中": "Recovering",
  "平台实例 get_status": "Platform instance get_status",
  "心跳兜底": "Heartbeat fallback",
  "账号登录态": "Login-state check",
  "群活跃度": "Group activity",
  "HTTP 健康检查": "HTTP health check",
  "TCP 端口探测": "TCP port probe",
  "无可用判定方式": "No detection method available",
  "监控与探活": "Monitoring & probing",
  "监控目标、探活周期、掉线/恢复判定阈值与登录态/群活跃度检查": "Targets, probe interval, offline/recovery thresholds, login-state / group-activity checks",
  "模型余额": "Model balance",
  "读取 AstrBot 已配置的模型提供商并查询账户余额；其他厂商可自定义余额接口": "Read configured model providers from AstrBot and query account balances; custom balance APIs are supported for other vendors",
  "Token 用量": "Token usage",
  "读取 AstrBot 模型请求账本统计 Token 用量；可设每日 / 每周定时推送": "Aggregate token usage from AstrBot's model request ledger; optional daily / weekly scheduled push",
  "告警渠道": "Alert channels",
  "邮件、Webhook、平台会话参数，以及企业微信 / 钉钉 / Bark / Server酱 / Telegram 推送渠道、降级顺序、重试与渠道熔断": "Email, webhook, platform-session and WeCom / DingTalk / Bark / ServerChan / Telegram settings, plus fallback order, retries and channel breaker",
  "先在「渠道优先级」勾选要用的渠道，下方只显示已勾选渠道的配置；取消勾选即隐藏并停用该渠道": "Check the channels you use in Channel priority; only checked channels show their settings below — unchecking hides and disables that channel",
  "告警策略": "Alert policy",
  "静默时段/维护窗口、ACK 与升级链、聚合、抖动抑制、每日摘要/周报与管理员限制": "Quiet hours / maintenance windows, ACK and escalation chain, aggregation, flap suppression, daily summary / weekly report and admin-only limit",
  "消息模板": "Message templates",
  "自定义各类通知正文；留空使用内置模板，支持占位符": "Customize notification bodies; leave blank for built-in templates. Placeholders are supported",
  "未知错误": "Unknown error",
  "当前 AstrBot 未提供数据库接口（需要 v4.30+）": "The AstrBot database API is not available (requires v4.30+)",
  "秒": "s",
  "分钟": "min",
  "天": "d",
  "小时": "h",
  "不可用": "Unavailable",
  "服务器状态不可用": "Server status unavailable",
  "<div class=\"sys-empty\">服务器状态不可用": "<div class=\"sys-empty\">Server status unavailable",
  "，不影响监控与告警功能</div>": ", monitoring and alerting are unaffected</div>",
  "采样于 ": "Sampled at ",
  "主机 CPU / 内存 / 磁盘 / 进程 / 网络": "Host CPU / memory / disk / processes / network",
  "CPU 使用率": "CPU usage",
  " 核": " cores",
  "系统负载": "Load average",
  "</span><span class=\"sys-unit\">1 分钟</span></div>": "</span><span class=\"sys-unit\">1 min</span></div>",
  "1 / 5 / 15 分钟 <b>": "1 / 5 / 15 min <b>",
  "</b> · 每核 <b>": "</b> · per core <b>",
  "<div class=\"sys-kv\"><span>仅 Linux / macOS 提供</span></div>": "<div class=\"sys-kv\"><span>Only available on Linux / macOS</span></div>",
  "内存": "Memory",
  "已用": "Used",
  "已用 <b>": "Used <b>",
  "</b> / 共 <b>": "</b> / total <b>",
  "交换分区": "Swap",
  "<div class=\"sys-kv\"><span>未启用 Swap</span></div>": "<div class=\"sys-kv\"><span>Swap disabled</span></div>",
  "磁盘（数据分区）": "Disk (data partition)",
  "</b> · 可用 ": "</b> · free ",
  "<div class=\"sys-kv\"><span>无法读取磁盘信息</span></div>": "<div class=\"sys-kv\"><span>Unable to read disk info</span></div>",
  "主进程": "Main process",
  "<span>内存 <b>": "<span>Memory <b>",
  "<span>线程 <b>": "<span>Threads <b>",
  "已运行 ": "Uptime ",
  "<div class=\"sys-kv\"><span>速率采样中，下次刷新可见…</span></div>": "<div class=\"sys-kv\"><span>Sampling rates, visible on next refresh…</span></div>",
  "网络吞吐": "Network throughput",
  "实时": "Live",
  "累计 ↑ <b>": "Total ↑ <b>",
  "主机运行": "Host uptime",
  "<div class=\"sys-kv\"><span>已开机 <b>": "<div class=\"sys-kv\"><span>Up for <b>",
  "趋势采样中（每轮探活会记录一个点）…": "Sampling trend (one point per probe cycle)…",
  "等待趋势采样": "Waiting for trend samples",
  "\" role=\"img\" aria-label=\"CPU 与内存使用率趋势\">": "\" role=\"img\" aria-label=\"CPU and memory usage trend\">",
  " 个采样点 · CPU ": " samples · CPU ",
  "% / 内存 ": "% / memory ",
  "暂无可用率数据": "No availability data",
  " 可用率 ": " availability ",
  "% · 掉线 ": "% · offline ",
  " 次": " times",
  "邮件": "Email",
  "平台会话": "Platform session",
  "企业微信": "WeCom",
  "钉钉": "DingTalk",
  "Server酱": "ServerChan",
  "平台会话(": "Platform session (",
  "未知渠道": "Unknown channel",
  "未知": "Unknown",
  "现金 ": "Cash ",
  "赠金 ": "Granted ",
  "冻结 ": "Frozen ",
  "可用授信 ": "Credit ",
  "总额 ": "Total ",
  " · 已用 ": " · used ",
  "未启用": "Disabled",
  "<div class=\"sys-empty\">模型余额查询未启用，可在「设置 → 模型余额」中开启</div>": "<div class=\"sys-empty\">Model balance query is disabled. Enable it under \"Settings → Model balance\".</div>",
  "<div class=\"sys-meta\">自定义余额源配置问题：": "<div class=\"sys-meta\">Custom balance source configuration issues: ",
  "查询中…": "Querying…",
  "<div class=\"sys-loading\">正在查询模型余额…</div>": "<div class=\"sys-loading\">Querying model balances…</div>",
  "更新于 ": "Updated ",
  " · 刷新中…": " · refreshing…",
  "<div class=\"sys-empty\">未在 AstrBot 中发现已配置的大模型提供商": "<div class=\"sys-empty\">No configured model providers found in AstrBot",
  "，也没有自定义余额源": ", and no custom balance sources either",
  "模型": "Model",
  "未适配": "Unsupported",
  "<div class=\"sys-kv\"><span class=\"balance-err\">暂不支持自动查询余额</span></div>": "<div class=\"sys-kv\"><span class=\"balance-err\">Automatic balance query is not supported yet</span></div>",
  "可在「设置 → 模型余额 → 自定义厂商余额接口」配置余额 URL": "Configure a balance URL under \"Settings → Model balance → Custom balance API\"",
  "<div class=\"sys-kv\"><span class=\"balance-err\">查询失败：": "<div class=\"sys-kv\"><span class=\"balance-err\">Query failed: ",
  " · <span class=\"balance-err\">低于阈值</span>": " · <span class=\"balance-err\">Below threshold</span>",
  "<div class=\"sys-meta\"><span class=\"balance-err\">低于阈值</span></div>": "<div class=\"sys-meta\"><span class=\"balance-err\">Below threshold</span></div>",
  "<div class=\"sys-kv\"><span>无可展示金额</span></div>": "<div class=\"sys-kv\"><span>No amount to display</span></div>",
  "<div class=\"sys-kv\"><span>调用 <b>": "<div class=\"sys-kv\"><span>Calls <b>",
  "</b> 次</span>": "</b> times</span>",
  "<span>成功 <b>": "<span>Succeeded <b>",
  "输入 ": "Input ",
  "（未缓存 ": " (uncached ",
  " / 缓存 ": " / cached ",
  "，命中 ": ", hit ",
  "）· 输出 ": ") · output ",
  "暂无记录": "No records",
  " 次</span></div>": " times</span></div>",
  "<div class=\"sys-kv\"><span>暂无记录</span></div>": "<div class=\"sys-kv\"><span>No records</span></div>",
  "近 7 天": "Last 7 days",
  "<div class=\"sys-empty\">Token 用量统计未启用，可在「设置 → Token 用量」中开启</div>": "<div class=\"sys-empty\">Token usage statistics are disabled. Enable them under \"Settings → Token usage\".</div>",
  "读取失败": "Failed to load",
  "统计中…": "Computing…",
  "<div class=\"sys-empty\">读取 Token 用量失败：": "<div class=\"sys-empty\">Failed to load token usage: ",
  "<div class=\"sys-loading\">正在统计 Token 用量…</div>": "<div class=\"sys-loading\">Computing token usage…</div>",
  "今日": "Today",
  "昨日": "Yesterday",
  "前 7 个完整自然日": "Previous 7 full calendar days",
  "按模型": "By model",
  "未知模型": "Unknown model",
  "按会话": "By session",
  "未知会话": "Unknown session",
  "按插件": "By plugin",
  "主流程": "Main pipeline",
  "\"></i>监控 <b>": "\"></i>Monitoring <b>",
  "已启用": "Enabled",
  "已停用": "Disabled",
  "<span class=\"chip\">目标 <b>": "<span class=\"chip\">Targets <b>",
  "\">渠道 <b>": "\">Channels <b>",
  "<span class=\"chip bad\">熔断 <b>": "<span class=\"chip bad\">Breaker <b>",
  "<span class=\"chip\" title=\"计划维护窗口内暂停所有告警\"><i class=\"dot\"></i>维护静默至 <b>": "<span class=\"chip\" title=\"All alerts paused during the maintenance window\"><i class=\"dot\"></i>Maintenance until <b>",
  "<span class=\"chip bad\">未送达 <b>": "<span class=\"chip bad\">Undelivered <b>",
  "<span class=\"chip\">更新于 <b>": "<span class=\"chip\">Updated <b>",
  "尚未配置监控目标": "No monitored targets configured",
  " 个目标需要关注": " target(s) need attention",
  "全部目标运行正常": "All targets are healthy",
  "等待第一轮探活数据": "Waiting for the first probe",
  "告警未送达，可在聊天中补发": "Alerts undelivered; resend them from chat",
  "没有待补发的告警": "No pending alerts to resend",
  "累计离线": "Offline for",
  "今日暂无离线记录": "No offline records today",
  " 个": " targets",
  "暂无监控目标，请在插件配置中设置 watch_target 或 watch_targets</div></div>": "No monitored targets. Set watch_target or watch_targets in the plugin configuration.</div></div>",
  "<span class=\"flag flag-blue\">已确认</span>": "<span class=\"flag flag-blue\">Acknowledged</span>",
  "<span class=\"flag flag-rose\">抖动中": "<span class=\"flag flag-rose\">Flapping",
  "<span class=\"flag flag-amber\">已升级": "<span class=\"flag flag-amber\">Escalated",
  "适配器异常": "Adapter error",
  "本机断网": "Host network down",
  "原因未判定": "Cause unknown",
  "<span class=\"flag flag-amber\" title=\"断网归因：外网连通性探测结果\">": "<span class=\"flag flag-amber\" title=\"Offline cause: external connectivity probe result\">",
  "运行正常": "Healthy",
  "等待状态确认": "Waiting for state",
  "\">最后错误：": "\">Last error: ",
  "<div class=\"t-metric\"><div class=\"m-label\">连续失败 / 成功</div><div class=\"m-value\">": "<div class=\"t-metric\"><div class=\"m-label\">Failed / succeeded</div><div class=\"m-value\">",
  "<div class=\"t-metric\"><div class=\"m-label\">最近探活</div><div class=\"m-value\">": "<div class=\"t-metric\"><div class=\"m-label\">Last probe</div><div class=\"m-value\">",
  "<div class=\"t-metric\"><div class=\"m-label\">今日掉线</div><div class=\"m-value\">": "<div class=\"t-metric\"><div class=\"m-label\">Offline today</div><div class=\"m-value\">",
  "<div class=\"t-metric\"><div class=\"m-label\">近 7 天</div><div class=\"m-value\">": "<div class=\"t-metric\"><div class=\"m-label\">Last 7 days</div><div class=\"m-value\">",
  " <span class=\"m-dim\">· 最长 ": " <span class=\"m-dim\">· longest ",
  "<div class=\"uptime\"><div class=\"uptime-row\"><span>今日可用率</span><span class=\"uptime-val\">": "<div class=\"uptime\"><div class=\"uptime-row\"><span>Today availability</span><span class=\"uptime-val\">",
  " 条": " entries",
  "暂无掉线或恢复事件</div>": "No offline or recovery events</div>",
  "<div class=\"ev-head\"><span>时间</span><span>目标</span><span>状态</span><span>判定方式</span><span>说明</span></div>": "<div class=\"ev-head\"><span>Time</span><span>Target</span><span>State</span><span>Method</span><span>Detail</span></div>",
  " 已启用": " enabled",
  "<div class=\"sys-empty\">未获取到渠道状态</div>": "<div class=\"sys-empty\">Failed to load channel status</div>",
  "配置不完整": "Incomplete config",
  "熔断中 ": "Breaker open ",
  "尚未测试": "Not tested yet",
  "可在设置中启用": "Enable in settings",
  "最近测试成功": "Last test succeeded",
  "最近测试失败": "Last test failed",
  " · 连续失败 ": " · consecutive failures: ",
  "\">测试</button>": "\">Test</button>",
  "其他设置": "Other settings",
  "未归类的配置项": "Uncategorized settings",
  "\" aria-label=\"移除 ": "\" aria-label=\"Remove ",
  "\" placeholder=\"输入后回车或点添加\">": "\" placeholder=\"Type and press Enter or click Add\">",
  "\">添加</button>": "\">Add</button>",
  "已开启": "On",
  "已关闭": "Off",
  "已设置，留空保持不变": "Set; leave blank to keep",
  "未设置": "Not set",
  "<section class=\"panel\" style=\"margin-top:16px\"><div class=\"empty\">暂无可配置项</div></section>": "<section class=\"panel\" style=\"margin-top:16px\"><div class=\"empty\">No settings available</div></section>",
  "加载中…": "Loading…",
  "有未保存的修改": "Unsaved changes",
  "已是最新": "Up to date",
  "正在加载设置…": "Loading settings…",
  "有未保存的修改，保存后立即生效": "Unsaved changes; they take effect after saving",
  "所有修改已保存": "All changes saved",
  "已填入 ": "Filled ",
  "，保存设置后生效": ", save settings to apply",
  "<div>检测到 ": "<div>Found ",
  " 个可用地址（点击可填入）：</div>": " candidate endpoints (click to fill):</div>",
  "（离线）": " (offline)",
  "（在线）": " (online)",
  "未检测到可用的 OneBot HTTP API": "No available OneBot HTTP API detected",
  "（已尝试端口：": " (tried ports: ",
  "（已尝试主机：": " (tried hosts: ",
  "；端口：": "; ports: ",
  "，请确认协议端已开启 HTTP 服务，或手动填写地址。": ", please confirm the OneBot HTTP server is enabled or fill in the URL manually.",
  "检测中…": "Detecting…",
  "接口返回异常": "Unexpected API response",
  "未检测到可用的 OneBot HTTP API，请确认协议端已开启 HTTP 服务": "No available OneBot HTTP API detected; please confirm the OneBot HTTP server is enabled",
  "检测失败：": "Detection failed: ",
  "<section class=\"panel\" style=\"margin-top:16px\"><div class=\"empty\">正在加载设置…</div></section>": "<section class=\"panel\" style=\"margin-top:16px\"><div class=\"empty\">Loading settings…</div></section>",
  "返回数据格式异常": "Unexpected response format",
  "设置已重新加载": "Settings reloaded",
  "导出设置": "Export settings",
  "导入设置": "Import settings",
  "导出设置（不含密钥）": "Export settings (no secrets)",
  "设置已导出": "Settings exported",
  "设置已导出（不含密钥，导入后请重新填写密钥）": "Settings exported (secrets excluded; re-enter secret fields after importing)",
  "导出失败：": "Export failed: ",
  "导入失败：": "Import failed: ",
  "导入失败：文件不是有效的 JSON": "Import failed: the file is not valid JSON",
  "选择要导入的设置文件": "Choose a settings file to import",
  "正在导入设置…": "Importing settings…",
  "设置已导入并保存，密钥字段保持原值": "Settings imported and saved; secret fields are unchanged",
  "设置已导入（已忽略不支持的选项 ": "Settings imported (ignored unsupported options: ",
  "<section class=\"panel\" style=\"margin-top:16px\"><div class=\"empty\">加载设置失败：": "<section class=\"panel\" style=\"margin-top:16px\"><div class=\"empty\">Failed to load settings: ",
  "加载设置失败：": "Failed to load settings: ",
  "没有需要保存的修改": "No changes to save",
  "请填写有效数字：": "Please enter a valid number: ",
  "视图桥接尚未就绪，无法保存设置": "View bridge is not ready; cannot save settings",
  "设置已保存（已忽略不支持的选项 ": "Settings saved (ignored unsupported options: ",
  "设置已保存并立即生效": "Settings saved and applied",
  "保存失败：": "Save failed: ",
  "· 插件设置": "· Plugin settings",
  "· 状态看板": "· Status Board",
  "加载看板数据失败：": "Failed to load dashboard data: ",
  "。请确认插件已启用并重载后再试。": ". Please confirm the plugin is enabled and reloaded, then try again.",
  "<div class=\"panel\" style=\"grid-column:1/-1;margin-top:0\"><div class=\"empty\">暂时无法读取看板数据</div></div>": "<div class=\"panel\" style=\"grid-column:1/-1;margin-top:0\"><div class=\"empty\">Unable to read dashboard data</div></div>",
  "刷新失败：": "Refresh failed: ",
  "，稍后会自动重试。": ", will retry automatically later.",
  "未检测到 AstrBot 视图桥接，请从 AstrBot WebUI 的「插件 → 看门狗 → 状态看板」打开此页面。": "AstrBot view bridge not detected. Open this page from AstrBot WebUI → \"Plugins → Watchdog → Status Board\".",
  "<span class=\"chip\">等待 AstrBot WebUI 连接</span>": "<span class=\"chip\">Waiting for AstrBot WebUI connection</span>",
  "等待连接": "Waiting for connection",
  "<div class=\"sys-empty\">等待从 AstrBot WebUI 打开此视图</div>": "<div class=\"sys-empty\">Open this view from AstrBot WebUI</div>",
  "请从 AstrBot WebUI 中打开此视图</div></div>": "Open this view from AstrBot WebUI</div></div>",
  "<div class=\"empty\">等待视图桥接就绪</div>": "<div class=\"empty\">Waiting for the view bridge</div>",
  "<section class=\"panel\" style=\"margin-top:16px\"><div class=\"empty\">请从 AstrBot WebUI 中打开此视图</div></section>": "<section class=\"panel\" style=\"margin-top:16px\"><div class=\"empty\">Open this view from AstrBot WebUI</div></section>",
  "探测 ": "Probe ",
  "已确认告警：": "Acknowledged alerts: ",
  "当前没有离线目标需要确认": "No offline targets to acknowledge",
  "已静默 ": "Muted ",
  " 分钟": " min",
  "（全部目标）": " (all targets)",
  "测试告警已发送": "Test alert sent",
  "渠道「": "Channel \"",
  "」测试发送成功": "\" test sent successfully",
  "已完成一轮探活": "Completed one probe cycle",
  "模型余额已刷新": "Model balances refreshed",
  "Token 用量已刷新": "Token usage refreshed",
  "操作完成": "Done",
  "视图桥接尚未就绪，无法执行操作": "View bridge is not ready; cannot run the action",
  "」测试失败，请检查配置与网络": "\" test failed; check configuration and network",
  "操作失败：": "Action failed: ",
  " ms）": " ms)",
  "：": ": ",
  "（": " (",
  "）": ")",
  "，": ", ",
  "、": ", ",
  "；": "; ",
  "「": "\"",
  "」": "\"",
  "看门狗 · 状态看板": "Watchdog · Status Board",
  "看门狗": "Watchdog",
  "状态看板": "Status Board",
  "设置": "Settings",
  "刷新": "Refresh",
  "立即探活一轮": "Run probe now",
  "重新加载": "Reload",
  "保存设置": "Save settings",
  "服务器状态": "Server status",
  "正在采集服务器状态…": "Collecting server status…",
  "运行趋势": "Trends",
  "服务器资源历史与近 7 天可用率": "Server resource history and 7-day availability",
  "CPU / 内存使用率": "CPU / memory usage",
  "趋势采样中…": "Sampling trend…",
  "近 7 天可用率": "7-day availability",
  "每日可用率": "Daily availability",
  "AstrBot 已配置大模型的账户余额": "Model account balances configured in AstrBot",
  "刷新余额": "Refresh balance",
  "正在读取模型余额…": "Reading model balances…",
  "来自 AstrBot 模型请求账本（含历史记录）": "From the AstrBot model request ledger (including history)",
  "刷新用量": "Refresh usage",
  "正在统计 Token 用量…": "Computing token usage…",
  "运行总览": "Overview",
  "全天候守护你的 QQ 机器人": "Always-on guard for your QQ bot",
  "实时监控协议端在线状态，出现异常时通过邮件、Webhook、平台会话及更多推送渠道第一时间通知你。": "Monitors the protocol endpoint in real time and notifies you immediately via email, webhook, platform sessions and more channels when something goes wrong.",
  "监控目标": "Monitored targets",
  "平台与服务目标": "Platform and service targets",
  "在线目标": "Online targets",
  "未送达告警": "Undelivered alerts",
  "待补发队列": "Retry queue",
  "今日掉线": "Offline today",
  "所有目标合计": "All targets combined",
  "0 个": "0",
  "自动刷新 10s": "Auto refresh 10s",
  "发送测试告警": "Send test alert",
  "全部静默 1h": "Mute all 1h",
  "通知渠道": "Notification channels",
  "各渠道启用 / 配置状态与单渠道测试": "Channel status / configuration and per-channel tests",
  "最近事件": "Recent events",
  "最近的状态切换记录": "Recent state transitions",
  "0 条": "0",
  "正在加载事件记录…": "Loading events…",
  "插件设置": "Plugin settings",
  "修改监控目标、告警渠道与通知策略。保存后立即生效，无需重载插件；授权码与 Webhook 密钥等敏感字段不会回显，留空表示保持原值。": "Edit monitored targets, alert channels and notification policies. Changes take effect immediately without reloading the plugin; sensitive fields such as auth codes and webhook secrets are never echoed back — leave them blank to keep the current value.",
  "保存后立即生效": "Takes effect immediately on save",
  "敏感字段不回显": "Sensitive fields are not echoed",
  "页面切换": "Switch page",
  "运行统计": "Runtime statistics",
  "\"><button type=\"button\" class=\"btn btn-ghost detect-btn\" data-detect-http>自动检测</button></div>": "\"><button type=\"button\" class=\"btn btn-ghost detect-btn\" data-detect-http>Detect</button></div>",
  "\" aria-label=\"显示或隐藏\"><svg viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"1.8\" stroke-linecap=\"round\" stroke-linejoin=\"round\" aria-hidden=\"true\"><path d=\"M2.5 12s3.5-6.5 9.5-6.5S21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z\"/><circle cx=\"12\" cy=\"12\" r=\"2.8\"/></svg></button></div>": "\" aria-label=\"Show or hide\"><svg viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"1.8\" stroke-linecap=\"round\" stroke-linejoin=\"round\" aria-hidden=\"true\"><path d=\"M2.5 12s3.5-6.5 9.5-6.5S21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z\"/><circle cx=\"12\" cy=\"12\" r=\"2.8\"/></svg></button></div>",
  "<svg viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"1.9\" stroke-linecap=\"round\" stroke-linejoin=\"round\" aria-hidden=\"true\"><circle cx=\"12\" cy=\"12\" r=\"8\"/><path d=\"M12 4v4M12 16v4M4 12h4M16 12h4\"/></svg>立即探测</button>": "<svg viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"1.9\" stroke-linecap=\"round\" stroke-linejoin=\"round\" aria-hidden=\"true\"><circle cx=\"12\" cy=\"12\" r=\"8\"/><path d=\"M12 4v4M12 16v4M4 12h4M16 12h4\"/></svg>Probe now</button>",
  "<svg viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\" stroke-linecap=\"round\" stroke-linejoin=\"round\" aria-hidden=\"true\"><path d=\"M5 12.5l4.2 4.2L19 7\"/></svg>确认告警</button>": "<svg viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"2\" stroke-linecap=\"round\" stroke-linejoin=\"round\" aria-hidden=\"true\"><path d=\"M5 12.5l4.2 4.2L19 7\"/></svg>Acknowledge</button>",
  "<svg viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"1.9\" stroke-linecap=\"round\" stroke-linejoin=\"round\" aria-hidden=\"true\"><path d=\"M5 11v2a7 7 0 0 0 14 0v-2\"/><path d=\"M12 3v9\"/><path d=\"M8 21h8\"/></svg>静默 1h</button>": "<svg viewBox=\"0 0 24 24\" fill=\"none\" stroke=\"currentColor\" stroke-width=\"1.9\" stroke-linecap=\"round\" stroke-linejoin=\"round\" aria-hidden=\"true\"><path d=\"M5 11v2a7 7 0 0 0 14 0v-2\"/><path d=\"M12 3v9\"/><path d=\"M8 21h8\"/></svg>Mute 1h</button>",
  "异常": "Abnormal"
};
  let currentLocale = "zh-CN";
  let langEn = false;
  const T = (text) => (langEn && text != null && Object.prototype.hasOwnProperty.call(EN_TEXT, text)) ? EN_TEXT[text] : text;

  const STATE_LABELS = {
    ONLINE: "在线", OFFLINE: "离线", SUSPECT: "可疑", RECOVERING: "恢复中"
  };
  const METHOD_LABELS = {
    instance: "平台实例 get_status",
    http: "HTTP /get_status",
    heartbeat: "心跳兜底",
    login: "账号登录态",
    group: "群活跃度",
    http_check: "HTTP 健康检查",
    tcp_check: "TCP 端口探测",
    none: "无可用判定方式"
  };
  const STATE_PATHS = {
    ONLINE: '<path d="M12 3.2l6.6 2.7v5.2c0 4.1-2.8 7-6.6 8.5-3.8-1.5-6.6-4.4-6.6-8.5V5.9L12 3.2z"/><path d="M9 12l2.2 2.2 4-4.2"/>',
    OFFLINE: '<path d="M12 4l8.5 15h-17L12 4z"/><path d="M12 9.5v4"/><circle cx="12" cy="16.4" r=".9" fill="currentColor" stroke="none"/>',
    SUSPECT: '<circle cx="12" cy="12" r="8.5"/><path d="M9.6 9.2a2.5 2.5 0 1 1 4 2c-.9.7-1.6 1.2-1.6 2.3"/><circle cx="12" cy="16.6" r=".9" fill="currentColor" stroke="none"/>',
    RECOVERING: '<path d="M20 12a8 8 0 1 1-2.3-5.6"/><path d="M20 4.5V10h-5.5"/>',
    UNKNOWN: '<circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 1.8"/>'
  };

  const state = { data: null, loaded: false, busy: false, booted: false };
  const SETTINGS_GROUPS = [
    {
      id: "monitor",
      title: "监控与探活",
      desc: "监控目标、探活周期、掉线/恢复判定阈值与登录态/群活跃度检查",
      open: true,
      keys: [
        "enabled", "watch_target", "watch_targets", "service_targets",
        "probe_interval", "offline_threshold", "online_threshold",
        "alert_cooldown", "repeat_alert_interval", "undelivered_retry_interval",
        "heartbeat_timeout", "probe_timeout", "http_status_url", "http_token",
        "connectivity_check_enable", "connectivity_check_urls", "connectivity_timeout",
        "check_login_info", "watch_groups", "group_idle_timeout", "check_group_events"
      ]
    },
    {
      id: "balance",
      title: "模型余额",
      desc: "读取 AstrBot 已配置的模型提供商并查询账户余额；其他厂商可自定义余额接口",
      open: false,
      keys: ["balance_enable", "balance_refresh_interval", "balance_alert_threshold", "balance_custom"]
    },
    {
      id: "usage",
      title: "Token 用量",
      desc: "读取 AstrBot 模型请求账本统计 Token 用量；可设每日 / 每周定时推送",
      open: false,
      keys: [
        "usage_enable", "usage_daily_enable", "usage_daily_time",
        "usage_weekly_enable", "usage_weekly_weekday", "usage_weekly_time"
      ]
    },
    {
      id: "channels",
      title: "告警渠道",
      desc: "先在「渠道优先级」勾选要用的渠道，下方只显示已勾选渠道的配置；取消勾选即隐藏并停用该渠道",
      open: true,
      keys: [
        "channel_order",
        "email_enable", "email_smtp_host", "email_smtp_port", "email_use_ssl",
        "email_username", "email_password", "email_sender", "email_recipients",
        "webhook_enable", "webhook_url", "webhook_secret", "webhook_type",
        "webhook_template", "webhook_sign_enable",
        "platform_enable", "platform_channel", "platform_umo",
        "wecom_enable", "wecom_url",
        "dingtalk_enable", "dingtalk_url", "dingtalk_secret",
        "bark_enable", "bark_server", "bark_key",
        "serverchan_enable", "serverchan_sendkey",
        "telegram_enable", "telegram_bot_token", "telegram_chat_id", "telegram_api_base",
        "dispatch_mode", "channel_retries",
        "channel_breaker_threshold", "channel_breaker_cooldown"
      ]
    },
    {
      id: "policy",
      title: "告警策略",
      desc: "静默时段/维护窗口、ACK 与升级链、聚合、抖动抑制、每日摘要/周报与管理员限制",
      open: true,
      keys: [
        "quiet_hours", "quiet_urgent_exception", "quiet_weekdays", "quiet_dates",
        "maintenance_windows",
        "escalate_after", "escalate_channels", "escalate_stages",
        "aggregate_alerts", "flap_window", "flap_hits",
        "daily_summary_enable", "daily_summary_time",
        "weekly_summary_enable", "weekly_summary_weekday", "weekly_summary_time",
        "admins_only"
      ]
    },
    {
      id: "templates",
      title: "消息模板",
      desc: "自定义各类通知正文；留空使用内置模板，支持占位符",
      open: false,
      keys: [
        "alert_template", "recover_template", "repeat_template",
        "escalate_template", "flap_template", "aggregate_template"
      ]
    }
  ];
  // 渠道优先级勾选值 → 该渠道在设置页展示/收起的字段（首项为启用开关）。
  const CHANNEL_FIELDS = {
    email: ["email_enable", "email_smtp_host", "email_smtp_port", "email_use_ssl",
      "email_username", "email_password", "email_sender", "email_recipients"],
    webhook: ["webhook_enable", "webhook_url", "webhook_secret", "webhook_type",
      "webhook_template", "webhook_sign_enable"],
    platform: ["platform_enable", "platform_channel", "platform_umo"],
    wecom: ["wecom_enable", "wecom_url"],
    dingtalk: ["dingtalk_enable", "dingtalk_url", "dingtalk_secret"],
    bark: ["bark_enable", "bark_server", "bark_key"],
    serverchan: ["serverchan_enable", "serverchan_sendkey"],
    telegram: ["telegram_enable", "telegram_bot_token", "telegram_chat_id", "telegram_api_base"]
  };
  const FIELD_CHANNEL = {};
  Object.keys(CHANNEL_FIELDS).forEach((channel) => {
    CHANNEL_FIELDS[channel].forEach((key) => { FIELD_CHANNEL[key] = channel; });
  });
  const settingsState = {
    loaded: false,
    loading: false,
    busy: false,
    schema: null,
    config: {},
    original: {},
    secretSet: {},
    view: "dashboard"
  };
  let refreshTimer = 0;
  let refreshing = false;
  let toastTimer = 0;

  const getBridge = () => window.AstrBotPluginView || window.AstrBotPluginPage || null;

  function errorMessage(err) {
    if (!err) return T("未知错误");
    if (typeof err === "string") return err;
    return err.message || err.error || String(err);
  }

  function fmtClock(ts) {
    if (!ts) return "—";
    const date = new Date(Number(ts) * 1000);
    if (Number.isNaN(date.getTime())) return "—";
    return date.toLocaleTimeString(currentLocale, { hour12: false });
  }

  function fmtEventTime(ts) {
    if (!ts) return "—";
    const date = new Date(Number(ts) * 1000);
    if (Number.isNaN(date.getTime())) return "—";
    const pad = (n) => String(n).padStart(2, "0");
    return `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
  }

  function fmtDuration(seconds) {
    const total = Math.max(0, Math.round(Number(seconds) || 0));
    if (total < 60) return `${total} ${T("秒")}`;
    const minutes = Math.floor(total / 60);
    if (minutes < 60) return `${minutes} ${T("分钟")}`;
    const hours = Math.floor(minutes / 60);
    const rem = minutes % 60;
    if (hours >= 24) {
      const days = Math.floor(hours / 24);
      const remHours = hours % 24;
      return `${days} ${T("天")} ${remHours} ${T("小时")}`;
    }
    return rem ? `${hours} ${T("小时")} ${rem} ${T("分钟")}` : `${hours} ${T("小时")}`;
  }

  function fmtBytes(value) {
    let n = Number(value);
    if (!Number.isFinite(n) || n < 0) return "—";
    const units = ["B", "KB", "MB", "GB", "TB"];
    let i = 0;
    while (n >= 1024 && i < units.length - 1) { n /= 1024; i += 1; }
    const text = i === 0 ? String(Math.round(n)) : (n >= 100 ? n.toFixed(0) : n.toFixed(1));
    return text + " " + units[i];
  }

  function fmtRate(value) {
    if (value == null || !Number.isFinite(Number(value))) return null;
    return fmtBytes(Number(value)) + "/s";
  }

  function sysBarClass(percent) {
    const p = Number(percent) || 0;
    return p >= 90 ? " bad" : p >= 75 ? " warn" : "";
  }

  function sysBar(percent) {
    const p = Math.max(0, Math.min(100, Number(percent) || 0));
    return '<div class="bar' + sysBarClass(p) + '"><span style="width:' + p.toFixed(1) + '%"></span></div>';
  }

  function sysCard(title, right, body, meta) {
    return '<div class="sys-card">' +
      '<div class="sys-card-head"><span class="sys-label">' + esc(title) + "</span>" +
      (right ? '<span class="sys-label">' + esc(right) + "</span>" : "") + "</div>" +
      body +
      (meta ? '<div class="sys-meta">' + meta + "</div>" : "") +
      "</div>";
  }

  function renderSystem(d) {
    const box = $("sysContent");
    if (!box) return;
    const s = d && d.system && typeof d.system === "object" ? d.system : null;
    const updated = $("sysUpdated");
    if (!s || !s.available) {
      if (updated) updated.textContent = T("不可用");
      const reason = s && s.reason ? T("（") + s.reason + T("）") : "";
      box.innerHTML = T('<div class="sys-empty">服务器状态不可用') + esc(reason) + T("，不影响监控与告警功能</div>");
      return;
    }
    const cpu = s.cpu || {};
    const mem = s.memory || {};
    const disk = s.disk || null;
    const proc = s.process || {};
    const host = s.system || {};
    const net = s.net || {};
    if (updated) updated.textContent = T("采样于 ") + fmtClock(s.collected_at);
    const hostSub = $("sysHostSub");
    if (hostSub) {
      const parts = [host.hostname, host.platform, host.python ? "Python " + host.python : ""].filter(Boolean);
      hostSub.textContent = parts.length ? parts.join(" · ") : T("主机 CPU / 内存 / 磁盘 / 进程 / 网络");
    }

    const cards = [];
    const cores = Math.max(1, Number(cpu.count) || 1);
    // CPU
    const cpuPct = Number(cpu.percent || 0);
    cards.push(sysCard(
      T("CPU 使用率"),
      (Number(cpu.count) || 0) + T(" 核"),
      '<div class="sys-main"><span class="sys-value">' + cpuPct.toFixed(1) + '%</span></div>' + sysBar(cpuPct),
      ""
    ));
    // Load average（Linux / macOS；进度条按「每核负载」折算）
    const load = Array.isArray(cpu.load_avg) && cpu.load_avg.length >= 3
      ? cpu.load_avg.slice(0, 3).map((x) => Number(x))
      : null;
    if (load && load.every((x) => Number.isFinite(x))) {
      const perCore = load[0] / cores;
      cards.push(sysCard(
        T("系统负载"),
        cores + T(" 核"),
        '<div class="sys-main"><span class="sys-value">' + load[0].toFixed(2) +
          T('</span><span class="sys-unit">1 分钟</span></div>') + sysBar(perCore * 100),
        T("1 / 5 / 15 分钟 <b>") + load.map((x) => x.toFixed(2)).join(" / ") +
          T("</b> · 每核 <b>") + perCore.toFixed(2) + "</b>"
      ));
    } else {
      cards.push(sysCard(
        T("系统负载"),
        "",
        T('<div class="sys-kv"><span>仅 Linux / macOS 提供</span></div>'),
        ""
      ));
    }
    // Memory
    const memPct = Number(mem.percent || 0);
    cards.push(sysCard(
      T("内存"),
      T("已用"),
      '<div class="sys-main"><span class="sys-value">' + memPct.toFixed(1) + '%</span></div>' + sysBar(memPct),
      T("已用 <b>") + fmtBytes(mem.used_bytes) + T("</b> / 共 <b>") + fmtBytes(mem.total_bytes) + "</b>"
    ));
    // Swap
    const swapTotal = Number(mem.swap_total_bytes || 0);
    if (swapTotal > 0) {
      const swapPct = Number(mem.swap_percent || 0);
      cards.push(sysCard(
        T("交换分区"),
        "Swap",
        '<div class="sys-main"><span class="sys-value">' + swapPct.toFixed(1) + '%</span></div>' + sysBar(swapPct),
        T("已用 <b>") + fmtBytes(mem.swap_used_bytes) + T("</b> / 共 <b>") + fmtBytes(swapTotal) + "</b>"
      ));
    } else {
      cards.push(sysCard(
        T("交换分区"),
        "Swap",
        T('<div class="sys-kv"><span>未启用 Swap</span></div>'),
        ""
      ));
    }
    // Disk
    if (disk) {
      const diskPct = Number(disk.percent || 0);
      cards.push(sysCard(
        T("磁盘（数据分区）"),
        T("已用"),
        '<div class="sys-main"><span class="sys-value">' + diskPct.toFixed(1) + '%</span></div>' + sysBar(diskPct),
        T("已用 <b>") + fmtBytes(disk.used_bytes) + T("</b> / 共 <b>") + fmtBytes(disk.total_bytes) + T("</b> · 可用 ") + fmtBytes(disk.free_bytes)
      ));
    } else {
      cards.push(sysCard(T("磁盘（数据分区）"), "", T('<div class="sys-kv"><span>无法读取磁盘信息</span></div>'), ""));
    }
    // Main process
    cards.push(sysCard(
      T("主进程"),
      proc.pid ? "PID " + proc.pid : "",
      '<div class="sys-kv">' +
        T("<span>内存 <b>") + fmtBytes(proc.rss_bytes) + "</b></span>" +
        "<span>CPU <b>" + Number(proc.cpu_percent || 0).toFixed(1) + "%</b></span>" +
        T("<span>线程 <b>") + Number(proc.threads || 0) + "</b></span>" +
      "</div>",
      T("已运行 ") + fmtDuration(proc.uptime_seconds)
    ));
    // Network
    const sentRate = fmtRate(net.sent_rate_bps);
    const recvRate = fmtRate(net.recv_rate_bps);
    const netBody = (sentRate == null && recvRate == null)
      ? T('<div class="sys-kv"><span>速率采样中，下次刷新可见…</span></div>')
      : '<div class="sys-kv">' +
          "<span>↑ <b>" + esc(sentRate || "—") + "</b></span>" +
          "<span>↓ <b>" + esc(recvRate || "—") + "</b></span>" +
        "</div>";
    cards.push(sysCard(
      T("网络吞吐"),
      T("实时"),
      netBody,
      T("累计 ↑ <b>") + fmtBytes(net.sent_bytes) + "</b> · ↓ <b>" + fmtBytes(net.recv_bytes) + "</b>"
    ));
    // Host
    cards.push(sysCard(
      T("主机运行"),
      host.hostname || "",
      T('<div class="sys-kv"><span>已开机 <b>') + fmtDuration(host.uptime_seconds) + "</b></span></div>",
      esc([host.platform, host.python ? "Python " + host.python : ""].filter(Boolean).join(" · "))
    ));
    box.innerHTML = '<div class="sys-grid sys-grid-server">' + cards.join("") + "</div>";
  }

  function trendClock(ts) {
    const date = new Date(Number(ts) * 1000);
    if (Number.isNaN(date.getTime())) return "—";
    const pad = (n) => String(n).padStart(2, "0");
    return pad(date.getHours()) + ":" + pad(date.getMinutes());
  }

  function renderSystemTrend(points) {
    const box = $("trendSystemChart");
    if (!box) return;
    const rows = (Array.isArray(points) ? points : []).filter((p) => p && Number.isFinite(Number(p.ts)));
    if (!rows.length) {
      box.className = "trend-empty";
      box.innerHTML = T("趋势采样中（每轮探活会记录一个点）…");
      const updated = $("trendUpdated");
      if (updated) updated.textContent = T("等待趋势采样");
      return;
    }
    const width = 520, height = 154, left = 34, right = 10, top = 10, bottom = 22;
    const plotW = width - left - right, plotH = height - top - bottom;
    const minTs = Math.min(...rows.map((p) => Number(p.ts)));
    const maxTs = Math.max(...rows.map((p) => Number(p.ts)));
    const xOf = (ts) => left + (maxTs === minTs ? plotW / 2 : ((Number(ts) - minTs) / (maxTs - minTs)) * plotW);
    const yOf = (v) => top + (1 - Math.max(0, Math.min(100, Number(v) || 0)) / 100) * plotH;
    const pathOf = (key) => rows.map((p, i) =>
      (i ? "L" : "M") + xOf(p.ts).toFixed(1) + " " + yOf(p[key]).toFixed(1)
    ).join(" ");
    const grid = [0, 25, 50, 75, 100].map((v) =>
      '<line x1="' + left + '" y1="' + yOf(v).toFixed(1) + '" x2="' + (width - right) + '" y2="' + yOf(v).toFixed(1) +
      '" stroke="rgba(148,163,184,0.14)" stroke-width="1"/>' +
      '<text x="' + (left - 6) + '" y="' + (yOf(v) + 3).toFixed(1) +
      '" text-anchor="end" font-size="9" fill="#64748b">' + v + "</text>"
    ).join("");
    const last = rows[rows.length - 1] || {};
    const dots = ["cpu", "memory"].map((key) => {
      const p = rows[rows.length - 1];
      if (!p) return "";
      const color = key === "cpu" ? "#60a5fa" : "#34d399";
      return '<circle cx="' + xOf(p.ts).toFixed(1) + '" cy="' + yOf(p[key]).toFixed(1) +
        '" r="3" fill="' + color + '"/>';
    }).join("");
    const xLabels =
      '<text x="' + left + '" y="' + (height - 5) + '" font-size="9" fill="#64748b">' + esc(trendClock(minTs)) + "</text>" +
      (maxTs !== minTs
        ? '<text x="' + (width - right) + '" y="' + (height - 5) + '" text-anchor="end" font-size="9" fill="#64748b">' + esc(trendClock(maxTs)) + "</text>"
        : "");
    box.className = "";
    box.innerHTML =
      '<svg class="trend-chart" viewBox="0 0 ' + width + " " + height + T('" role="img" aria-label="CPU 与内存使用率趋势">') +
        grid +
        '<path d="' + pathOf("cpu") + '" fill="none" stroke="#60a5fa" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>' +
        '<path d="' + pathOf("memory") + '" fill="none" stroke="#34d399" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>' +
        dots + xLabels +
      "</svg>";
    const updated = $("trendUpdated");
    if (updated) {
      updated.textContent = rows.length + T(" 个采样点 · CPU ") + Number(last.cpu || 0).toFixed(1) +
        T("% / 内存 ") + Number(last.memory || 0).toFixed(1) + "%";
    }
  }

  function renderAvailabilityTrend(rows) {
    const box = $("trendAvailChart");
    if (!box) return;
    const list = (Array.isArray(rows) ? rows : []).filter((r) => r && typeof r === "object");
    if (!list.length) {
      box.className = "trend-empty";
      box.innerHTML = T("暂无可用率数据");
      return;
    }
    box.className = "";
    box.innerHTML = '<div class="trend-bars">' + list.map((r) => {
      const up = Math.max(0, Math.min(100, Number(r.uptime) || 0));
      const cls = up >= 99 ? "" : up >= 95 ? "warn" : "bad";
      const label = String(r.label || r.date || "");
      const title = label + T(" 可用率 ") + up.toFixed(2) + T("% · 掉线 ") + Number(r.offline_count || 0) + T(" 次");
      return '<div class="trend-bar-col" title="' + esc(title) + '">' +
        '<span class="trend-bar-val">' + up.toFixed(1) + "%</span>" +
        '<div class="trend-bar-track"><div class="trend-bar-fill ' + cls + '" style="height:' + Math.max(2, up).toFixed(1) + '%"></div></div>' +
        '<span class="trend-bar-label">' + esc(label) + "</span>" +
        "</div>";
    }).join("") + "</div>";
  }

  function renderTrend(d) {
    const trend = d && d.trend && typeof d.trend === "object" ? d.trend : {};
    renderSystemTrend(trend.system);
    renderAvailabilityTrend(trend.availability);
  }

  function channelLabel(name) {
    const raw = String(name || "");
    if (raw === "email") return T("邮件");
    if (raw === "webhook") return "Webhook";
    if (raw === "platform") return T("平台会话");
    if (raw === "wecom") return T("企业微信");
    if (raw === "dingtalk") return T("钉钉");
    if (raw === "bark") return "Bark";
    if (raw === "serverchan") return T("Server酱");
    if (raw === "telegram") return "Telegram";
    if (raw.startsWith("platform:")) return T("平台会话(") + raw.slice(9) + ")";
    return raw || T("未知渠道");
  }

  function stateLower(value) {
    const s = String(value || "UNKNOWN").toUpperCase();
    return ["ONLINE", "OFFLINE", "SUSPECT", "RECOVERING"].includes(s) ? s.toLowerCase() : "unknown";
  }

  function stateLabel(value) {
    const s = String(value || "").toUpperCase();
    const label = STATE_LABELS[s];
    if (label) return T(label);
    return value ? String(value) : T("未知");
  }

  function showToast(message, kind) {
    const el = $("toast");
    el.textContent = message;
    el.className = "toast show " + (kind === "error" ? "error" : "ok");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { el.className = "toast"; }, 3400);
  }

  function showNotice(message, info) {
    const box = $("notice");
    $("noticeText").textContent = message;
    box.className = "notice" + (info ? " info" : "");
    box.hidden = false;
  }

  function hideNotice() {
    $("notice").hidden = true;
  }

  // ------------------------------------------------------------------
  // 视图本地化：静态 HTML 文案（精确文本/属性）+ 动态文案（T()）
  // ------------------------------------------------------------------
  const STATIC_TEXT_ORIG = new WeakMap();
  const STATIC_ATTR_ORIG = new WeakMap();
  const I18N_ATTRS = ["placeholder", "title", "aria-label"];
  let localeApplied = false;

  function hasOwn(obj, key) {
    return Object.prototype.hasOwnProperty.call(obj, key);
  }

  function normalizeLocale(locale) {
    return String(locale || "").toLowerCase().indexOf("en") === 0 ? "en-US" : "zh-CN";
  }

  function applyStaticLang() {
    document.documentElement.lang = langEn ? "en" : "zh-CN";
    document.title = T("看门狗 · 状态看板");
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    let node;
    while ((node = walker.nextNode())) {
      const parent = node.parentElement;
      if (!parent || (parent.closest && parent.closest("script,style"))) continue;
      let original = STATIC_TEXT_ORIG.get(node);
      if (original === undefined) {
        original = node.nodeValue;
        STATIC_TEXT_ORIG.set(node, original);
      }
      const key = String(original || "").trim();
      if (!langEn || !key || !hasOwn(EN_TEXT, key)) {
        if (node.nodeValue !== original) node.nodeValue = original;
        continue;
      }
      const idx = original.indexOf(key);
      const next = original.slice(0, idx) + EN_TEXT[key] + original.slice(idx + key.length);
      if (node.nodeValue !== next) node.nodeValue = next;
    }
    document.querySelectorAll("[placeholder],[title],[aria-label]").forEach((el) => {
      let store = STATIC_ATTR_ORIG.get(el);
      if (!store) {
        store = {};
        STATIC_ATTR_ORIG.set(el, store);
      }
      I18N_ATTRS.forEach((attr) => {
        if (!el.hasAttribute(attr)) return;
        if (!(attr in store)) store[attr] = el.getAttribute(attr);
        const raw = store[attr];
        const key = String(raw || "").trim();
        const next = langEn && key && hasOwn(EN_TEXT, key)
          ? raw.replace(key, EN_TEXT[key])
          : raw;
        if (el.getAttribute(attr) !== next) el.setAttribute(attr, next);
      });
    });
  }

  function applyLocale(locale) {
    const next = normalizeLocale(locale);
    const changed = !localeApplied || next !== currentLocale;
    currentLocale = next;
    langEn = next === "en-US";
    localeApplied = true;
    applyStaticLang();
    const subTitle = $("pageSubTitle");
    if (subTitle) {
      subTitle.textContent = settingsState.view === "settings" ? T("· 插件设置") : T("· 状态看板");
    }
    if (!changed) return;
    if (state.loaded && state.data) render(state.data);
    if (settingsState.loaded) {
      renderSettings();
      updateSaveState();
      // 设置项文案由后端按 locale 提供，切换语言后重新拉取。
      loadSettings(false);
    }
  }

  function fmtMoney(amount, currency) {
    const n = Number(amount);
    if (!Number.isFinite(n)) return "—";
    const code = String(currency || "CNY").toUpperCase();
    const sym = { CNY: "¥", RMB: "¥", USD: "$", EUR: "€", GBP: "£", JPY: "JP¥", HKD: "HK$" }[code];
    const text = Math.abs(n).toLocaleString(currentLocale, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
    return (n < 0 ? "-" : "") + (sym ? sym + text : text + " " + code);
  }

  function renderBalanceEntry(entry, threshold) {
    const cur = entry.currency || "CNY";
    const total = Number(entry.total);
    const low = threshold > 0 && Number.isFinite(total) && total <= threshold;
    const main = '<div class="sys-main"><span class="sys-value' + (low ? " balance-low" : "") + '">' +
      esc(fmtMoney(entry.total, cur)) + "</span></div>";
    const meta = [];
    if (entry.cash != null) meta.push(T("现金 ") + fmtMoney(entry.cash, cur));
    if (entry.gifted != null) meta.push(T("赠金 ") + fmtMoney(entry.gifted, cur));
    if (entry.frozen != null && Number(entry.frozen) > 0) meta.push(T("冻结 ") + fmtMoney(entry.frozen, cur));
    if (entry.credit != null) meta.push(T("可用授信 ") + fmtMoney(entry.credit, cur));
    if (entry.spent != null && entry.limit != null) {
      meta.push(T("总额 ") + fmtMoney(entry.limit, cur) + T(" · 已用 ") + fmtMoney(entry.spent, cur));
    }
    return { main, meta: meta.join(" · "), low };
  }

  function renderBalance(d) {
    const box = $("balanceContent");
    if (!box) return;
    const updated = $("balanceUpdated");
    const b = d && d.balance && typeof d.balance === "object" ? d.balance : null;
    if (!b || !b.enabled) {
      if (updated) updated.textContent = T("未启用");
      box.innerHTML = T('<div class="sys-empty">模型余额查询未启用，可在「设置 → 模型余额」中开启</div>');
      return;
    }
    const providers = Array.isArray(b.providers) ? b.providers : [];
    const errors = Array.isArray(b.errors) ? b.errors : [];
    const threshold = Number(b.threshold || 0);
    const errHtml = errors.length
      ? T('<div class="sys-meta">自定义余额源配置问题：') + errors.map((e) => esc(e)).join(T("；")) + "</div>"
      : "";
    if (!b.updated_at) {
      if (updated) updated.textContent = T("查询中…");
      box.innerHTML = T('<div class="sys-loading">正在查询模型余额…</div>') + errHtml;
      return;
    }
    if (updated) updated.textContent = T("更新于 ") + fmtClock(b.updated_at) + (b.stale ? T(" · 刷新中…") : "");
    if (!providers.length) {
      box.innerHTML = T('<div class="sys-empty">未在 AstrBot 中发现已配置的大模型提供商') +
        (errors.length ? "" : T("，也没有自定义余额源")) + "</div>" + errHtml;
      return;
    }
    const cards = providers.map((item) => {
      const name = item.name || item.id || T("模型");
      if (item.supported === false) {
        return sysCard(
          name,
          T("未适配"),
          T('<div class="sys-kv"><span class="balance-err">暂不支持自动查询余额</span></div>'),
          T("可在「设置 → 模型余额 → 自定义厂商余额接口」配置余额 URL")
        );
      }
      const accounts = Array.isArray(item.accounts) ? item.accounts : [];
      const right = item.vendor_label || "";
      if (!accounts.length) {
        return sysCard(
          name,
          right,
          T('<div class="sys-kv"><span class="balance-err">查询失败：') + esc(item.error || T("未知错误")) + "</span></div>",
          ""
        );
      }
      const chunks = [];
      accounts.forEach((acc) => {
        if (!acc || typeof acc !== "object") return;
        const prefix = accounts.length > 1
          ? '<div class="sys-meta">Key ' + esc(acc.hint || "") + "</div>"
          : "";
        if (acc.ok) {
          const entries = Array.isArray(acc.balances) ? acc.balances : [];
          const html = entries.map((entry) => {
            const rendered = renderBalanceEntry(entry || {}, threshold);
            const metaHtml = rendered.meta
              ? '<div class="sys-meta">' + esc(rendered.meta) + (rendered.low ? T(' · <span class="balance-err">低于阈值</span>') : "") + "</div>"
              : (rendered.low ? T('<div class="sys-meta"><span class="balance-err">低于阈值</span></div>') : "");
            return rendered.main + metaHtml;
          }).join("");
          chunks.push(prefix + (html || T('<div class="sys-kv"><span>无可展示金额</span></div>')));
        } else {
          chunks.push(prefix + T('<div class="sys-kv"><span class="balance-err">查询失败：') +
            esc(acc.error || T("未知错误")) + "</span></div>");
        }
      });
      return sysCard(name, right, chunks.join(""), "");
    });
    box.innerHTML = '<div class="sys-grid">' + cards.join("") + "</div>" + errHtml;
  }

  function fmtTokens(value) {
    const n = Number(value || 0);
    return Number.isFinite(n) ? n.toLocaleString(currentLocale) : "0";
  }

  function fmtHitRate(rate) {
    if (rate === null || rate === undefined) return "—";
    const n = Number(rate);
    return Number.isFinite(n) ? (n * 100).toFixed(1) + "%" : "—";
  }

  function usageSummaryCard(label, summary, sub) {
    const data = summary && typeof summary === "object" ? summary : {};
    const calls = Number(data.calls || 0);
    const body = '<div class="sys-main"><span class="sys-value">' + esc(fmtTokens(data.total)) +
      '</span><span class="sys-unit">tokens</span></div>' +
      T('<div class="sys-kv"><span>调用 <b>') + esc(fmtTokens(calls)) + T("</b> 次</span>") +
      T("<span>成功 <b>") + esc(fmtTokens(data.success)) + "</b></span></div>";
    const meta = calls
      ? T("输入 ") + esc(fmtTokens(data.input)) + T("（未缓存 ") + esc(fmtTokens(data.input_other)) +
        T(" / 缓存 ") + esc(fmtTokens(data.input_cached)) + T("，命中 ") + esc(fmtHitRate(data.cache_hit_rate)) +
        T("）· 输出 ") + esc(fmtTokens(data.output))
      : T("暂无记录");
    return sysCard(label, sub || "", body, meta);
  }

  function usageListCard(title, items, unknownText) {
    const list = Array.isArray(items) ? items : [];
    const rows = list.map((item) => {
      const raw = item && item.name ? String(item.name) : "";
      const name = raw || unknownText;
      return '<div class="usage-row"><span class="usage-row-name" title="' + esc(name) + '">' +
        esc(name) + '</span><span class="usage-row-val">' + esc(fmtTokens(item && item.total)) +
        " · " + esc(fmtTokens(item && item.calls)) + T(" 次</span></div>");
    }).join("");
    const body = rows
      ? '<div class="usage-list">' + rows + "</div>"
      : T('<div class="sys-kv"><span>暂无记录</span></div>');
    return sysCard(title, T("近 7 天"), body, "");
  }

  function renderUsage(d) {
    const box = $("usageContent");
    if (!box) return;
    const updated = $("usageUpdated");
    const u = d && d.usage && typeof d.usage === "object" ? d.usage : null;
    if (!u || !u.enabled) {
      if (updated) updated.textContent = T("未启用");
      box.innerHTML = T('<div class="sys-empty">Token 用量统计未启用，可在「设置 → Token 用量」中开启</div>');
      return;
    }
    if (!u.updated_at) {
      if (updated) updated.textContent = u.error ? T("读取失败") : T("统计中…");
      box.innerHTML = u.error
        ? T('<div class="sys-empty">读取 Token 用量失败：') + esc(T(u.error)) + "</div>"
        : T('<div class="sys-loading">正在统计 Token 用量…</div>');
      return;
    }
    if (updated) updated.textContent = T("更新于 ") + fmtClock(u.updated_at) + (u.stale ? T(" · 刷新中…") : "");
    const week = u.week || {};
    const summary = '<div class="sys-grid">' +
      usageSummaryCard(T("今日"), u.today, T("今日")) +
      usageSummaryCard(T("昨日"), u.yesterday, T("昨日")) +
      usageSummaryCard(T("近 7 天"), week, T("前 7 个完整自然日")) +
      "</div>";
    const detail = '<div class="sys-grid" style="margin-top:10px">' +
      usageListCard(T("按模型"), week.models, T("未知模型")) +
      usageListCard(T("按会话"), week.sessions, T("未知会话")) +
      usageListCard(T("按插件"), week.plugins, T("主流程")) +
      "</div>";
    box.innerHTML = summary + detail +
      (u.error ? '<div class="sys-meta">' + esc(T(u.error)) + "</div>" : "");
  }

  function renderHero(d) {
    const targets = Array.isArray(d.targets) ? d.targets : [];
    const channels = Array.isArray(d.channels) ? d.channels : [];
    const breaker = d.breaker && typeof d.breaker === "object" ? Object.keys(d.breaker) : [];
    const undelivered = Number(d.undelivered || 0);
    const updated = fmtClock(d.now || Date.now() / 1000);
    const parts = [];
    parts.push(
      '<span class="chip"><i class="dot ' + (d.enabled ? "green" : "rose") + T('"></i>监控 <b>') +
      (d.enabled ? T("已启用") : T("已停用")) + "</b></span>"
    );
    parts.push(T('<span class="chip">目标 <b>') + targets.length + "</b></span>");
    parts.push('<span class="chip" title="' + esc(channels.map(channelLabel).join(T("、"))) + T('">渠道 <b>') + channels.length + "</b></span>");
    if (breaker.length) {
      parts.push(T('<span class="chip bad">熔断 <b>') + breaker.length + "</b></span>");
    }
    const maint = d.trend && d.trend.maintenance;
    if (maint && maint.active) {
      parts.push(T('<span class="chip" title="计划维护窗口内暂停所有告警"><i class="dot"></i>维护静默至 <b>') + esc(fmtClock(maint.until)) + "</b></span>");
    }
    if (undelivered > 0) {
      parts.push(T('<span class="chip bad">未送达 <b>') + undelivered + "</b></span>");
    }
    if (channels.length) {
      parts.push('<span class="chip">' + esc(channels.map(channelLabel).join(" · ")) + "</span>");
    }
    parts.push(T('<span class="chip">更新于 <b>') + esc(updated) + "</b></span>");
    $("heroChips").innerHTML = parts.join("");
  }

  function renderStats(d) {
    const targets = Array.isArray(d.targets) ? d.targets : [];
    const online = targets.filter((t) => String(t.state || "").toUpperCase() === "ONLINE").length;
    const abnormal = targets.length - online;
    const undelivered = Number(d.undelivered || 0);
    let todayCount = 0;
    let todaySeconds = 0;
    targets.forEach((t) => {
      todayCount += Number(t.today_offline || 0);
      todaySeconds += Number(t.today_offline_seconds || 0);
    });

    $("statTargets").textContent = String(targets.length);
    $("statTargetsSub").textContent = targets.length
      ? `${T("在线")} ${online} · ${T("异常")} ${abnormal}`
      : T("尚未配置监控目标");
    $("statOnline").textContent = String(online);
    $("statOnlineSub").textContent = targets.length
      ? (abnormal ? `${abnormal}${T(" 个目标需要关注")}` : T("全部目标运行正常"))
      : T("等待第一轮探活数据");
    $("statUndelivered").textContent = String(undelivered);
    $("statUndeliveredSub").textContent = undelivered > 0 ? T("告警未送达，可在聊天中补发") : T("没有待补发的告警");
    $("statOffline").textContent = String(todayCount);
    $("statOfflineSub").textContent = todaySeconds > 0
      ? `${T("累计离线")} ${fmtDuration(todaySeconds)}`
      : T("今日暂无离线记录");
    $("targetCount").textContent = targets.length + T(" 个");
  }

  function renderTargets(d) {
    const targets = Array.isArray(d.targets) ? d.targets : [];
    const box = $("targets");
    if (!targets.length) {
      box.innerHTML = '<div class="panel" style="grid-column:1/-1;margin-top:0"><div class="empty">' +
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="8.5"/><path d="M12 1.8v3.2M12 19v3.2M1.8 12h3.2M19 12h3.2"/></svg>' +
        T("暂无监控目标，请在插件配置中设置 watch_target 或 watch_targets</div></div>");
      return;
    }
    box.innerHTML = targets.map((t) => {
      const rawState = String(t.state || "UNKNOWN").toUpperCase();
      const sl = stateLower(rawState);
      const label = stateLabel(rawState);
      const fail = Number(t.fail_streak || 0);
      const ok = Number(t.ok_streak || 0);
      const todayCount = Number(t.today_offline || 0);
      const todaySeconds = Number(t.today_offline_seconds || 0);
      const weekCount = Number(t.week_offline || 0);
      const weekMax = Number(t.week_max_offline_seconds || 0);
      const uptime = Math.max(0, Math.min(100, 100 * (1 - todaySeconds / 86400)));
      const barClass = uptime >= 99 ? "" : uptime >= 95 ? "warn" : "bad";
      const flags = [];
      if (t.acked) flags.push(T('<span class="flag flag-blue">已确认</span>'));
      if (t.flapping) {
        flags.push(T('<span class="flag flag-rose">抖动中') + (Number(t.flap_count) > 0 ? " ×" + Number(t.flap_count) : "") + "</span>");
      }
      if (t.escalated) {
        flags.push(T('<span class="flag flag-amber">已升级') + (Number(t.escalate_level) > 0 ? " L" + Number(t.escalate_level) : "") + "</span>");
      }
      const causeMap = { target_only: T("适配器异常"), host_network: T("本机断网"), unknown: T("原因未判定") };
      if (rawState === "OFFLINE" && t.offline_cause) {
        flags.push(T('<span class="flag flag-amber" title="断网归因：外网连通性探测结果">') + esc(causeMap[String(t.offline_cause)] || T("原因未判定")) + "</span>");
      }
      const flagHtml = flags.length
        ? flags.join("")
        : '<span class="t-hint">' + (rawState === "ONLINE" ? T("运行正常") : T("等待状态确认")) + "</span>";

      const actions = [];
      actions.push(
        '<button type="button" class="btn btn-soft btn-sm" data-act="probe" data-target="' + esc(t.target) + '">' +
        T('<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="8"/><path d="M12 4v4M12 16v4M4 12h4M16 12h4"/></svg>立即探测</button>')
      );
      if (rawState === "OFFLINE") {
        actions.push(
          '<button type="button" class="btn btn-primary btn-sm" data-act="ack" data-target="' + esc(t.target) + '">' +
          T('<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 12.5l4.2 4.2L19 7"/></svg>确认告警</button>')
        );
      }
      actions.push(
        '<button type="button" class="btn btn-ghost btn-sm" data-act="mute" data-minutes="60" data-target="' + esc(t.target) + '">' +
        T('<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M5 11v2a7 7 0 0 0 14 0v-2"/><path d="M12 3v9"/><path d="M8 21h8"/></svg>静默 1h</button>')
      );

      const errorHtml = t.last_error
        ? '<div class="t-error" title="' + esc(t.last_error) + T('">最后错误：') + esc(t.last_error) + "</div>"
        : "";

      return '<article class="target" data-state="' + esc(rawState) + '">' +
        '<div class="t-head">' +
          '<div class="t-avatar" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">' +
            (STATE_PATHS[rawState] || STATE_PATHS.UNKNOWN) + "</svg></div>" +
          '<div class="t-info"><div class="t-name">' + esc(t.target) + '</div><div class="t-flags">' + flagHtml + "</div></div>" +
          '<span class="badge st-' + sl + '"><i class="dot"></i>' + esc(label) + "</span>" +
        "</div>" +
        '<div class="t-grid">' +
          T('<div class="t-metric"><div class="m-label">连续失败 / 成功</div><div class="m-value">') + fail + " / " + ok + "</div></div>" +
          T('<div class="t-metric"><div class="m-label">最近探活</div><div class="m-value">') + esc(fmtClock(t.last_probe_ts)) + "</div></div>" +
          T('<div class="t-metric"><div class="m-label">今日掉线</div><div class="m-value">') + todayCount + T(" 次") +
            (todaySeconds > 0 ? ' <span class="m-dim">· ' + esc(fmtDuration(todaySeconds)) + "</span>" : "") + "</div></div>" +
          T('<div class="t-metric"><div class="m-label">近 7 天</div><div class="m-value">') + weekCount + T(" 次") +
            (weekMax > 0 ? T(' <span class="m-dim">· 最长 ') + esc(fmtDuration(weekMax)) + "</span>" : "") + "</div></div>" +
        "</div>" +
        T('<div class="uptime"><div class="uptime-row"><span>今日可用率</span><span class="uptime-val">') +
          uptime.toFixed(2) + '%</span></div><div class="bar ' + barClass + '"><span style="width:' +
          uptime.toFixed(2) + '%"></span></div></div>' +
        errorHtml +
        '<div class="t-actions">' + actions.join("") + "</div>" +
        "</article>";
    }).join("");
  }

  function renderEvents(d) {
    const events = Array.isArray(d.events) ? d.events : [];
    $("eventCount").textContent = events.length + T(" 条");
    if (!events.length) {
      $("events").innerHTML = '<div class="empty">' +
        '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 1.8"/></svg>' +
        T("暂无掉线或恢复事件</div>");
      return;
    }
    const head = T('<div class="ev-head"><span>时间</span><span>目标</span><span>状态</span><span>判定方式</span><span>说明</span></div>');
    const rows = events.map((e) => {
      const rawState = String(e.state || "").toUpperCase();
      const methodLabel = T(METHOD_LABELS[String(e.method || "")] || (e.method || "—"));
      return '<div class="ev-row">' +
        '<span class="ev-time">' + esc(fmtEventTime(e.ts)) + "</span>" +
        '<span class="ev-target">' + esc(e.target || "—") + "</span>" +
        '<span class="ev-state-cell"><span class="badge badge-sm st-' + stateLower(rawState) + '"><i class="dot"></i>' + esc(stateLabel(rawState)) + "</span></span>" +
        '<span class="ev-method">' + esc(methodLabel) + "</span>" +
        '<span class="ev-reason" title="' + esc(e.reason || "") + '">' + esc(e.reason || "—") + "</span>" +
        "</div>";
    }).join("");
    $("events").innerHTML = head + rows;
  }

  function renderChannels(d) {
    const box = $("channelsContent");
    if (!box) return;
    const details = Array.isArray(d && d.channel_details) ? d.channel_details : [];
    const enabled = details.filter((c) => c && c.enabled);
    const countEl = $("channelCount");
    if (countEl) countEl.textContent = enabled.length + " / " + details.length + T(" 已启用");
    if (!details.length) {
      box.innerHTML = T('<div class="sys-empty">未获取到渠道状态</div>');
      return;
    }
    box.innerHTML = details.map((c) => {
      const key = String(c.key || "");
      const label = channelLabel(key);
      const isEnabled = Boolean(c.enabled);
      const configured = Boolean(c.configured);
      const issues = Array.isArray(c.issues) ? c.issues : [];
      const breaker = c.breaker && typeof c.breaker === "object" ? c.breaker : {};
      let badgeCls = "ch-off";
      let badgeText = T("未启用");
      if (isEnabled && configured) {
        badgeCls = "ch-ok";
        badgeText = T("已启用");
      } else if (isEnabled) {
        badgeCls = "ch-warn";
        badgeText = T("配置不完整");
      }
      if (breaker.open) {
        badgeCls = "ch-fail";
        badgeText = T("熔断中 ") + fmtDuration(Number(breaker.remaining || 0));
      }
      const last = isEnabled && c.last_test && typeof c.last_test === "object" ? c.last_test : null;
      let metaText = isEnabled ? T("尚未测试") : T("可在设置中启用");
      if (last) metaText = (last.ok ? T("最近测试成功") : T("最近测试失败")) + " · " + fmtClock(last.ts);
      if (Number(breaker.failures || 0) > 0) {
        metaText += T(" · 连续失败 ") + Number(breaker.failures) + T(" 次");
      }
      const issueHtml = issues.length
        ? '<div class="ch-issues">' + issues.map((item) => esc(item)).join("<br>") + "</div>"
        : "";
      const testBtn = isEnabled && configured
        ? '<button type="button" class="btn btn-ghost btn-sm" data-act="test_channel" data-channel="' +
          esc(key) + T('">测试</button>')
        : "";
      return '<div class="ch-card' + (isEnabled ? "" : " is-off") + '">' +
        '<div class="ch-head"><span class="ch-name">' + esc(label) +
        '</span><span class="ch-badge ' + badgeCls + '">' + esc(badgeText) + "</span></div>" +
        '<div class="ch-meta">' + esc(metaText) + "</div>" +
        issueHtml +
        '<div class="ch-actions">' + testBtn + "</div></div>";
    }).join("");
  }

  function render(d) {
    state.data = d;
    state.loaded = true;
    renderSystem(d);
    renderTrend(d);
    renderBalance(d);
    renderUsage(d);
    renderHero(d);
    renderStats(d);
    renderChannels(d);
    renderTargets(d);
    renderEvents(d);
  }

  function deepCopy(value) {
    try {
      return JSON.parse(JSON.stringify(value));
    } catch (err) {
      return value;
    }
  }

  function normalizeConfig(schema, config) {
    const out = {};
    const src = config && typeof config === "object" ? config : {};
    Object.keys(schema || {}).forEach((key) => {
      const meta = schema[key] || {};
      const value = Object.prototype.hasOwnProperty.call(src, key) ? src[key] : meta.default;
      if (meta.secret) {
        out[key] = "";
        return;
      }
      if (meta.type === "bool") {
        out[key] = Boolean(value);
      } else if (meta.type === "list") {
        let list = Array.isArray(value) ? value.map((item) => String(item)) : [];
        // 只保留合法选项，避免历史污染值（如 qq_official/webchat 误存进渠道优先级）持续报错。
        if (Array.isArray(meta.options) && meta.options.length) {
          const allowed = meta.options.map((item) => String(item));
          list = list.filter((item) => allowed.indexOf(item) >= 0);
        }
        out[key] = list;
      } else if (meta.type === "int" || meta.type === "float") {
        out[key] = value === "" || value == null ? "" : Number(value);
      } else {
        out[key] = value == null ? "" : String(value);
      }
    });
    return out;
  }

  function settingsGroups() {
    const schema = settingsState.schema || {};
    const known = new Set();
    const groups = SETTINGS_GROUPS.map((group) => {
      const keys = group.keys.filter((key) => Object.prototype.hasOwnProperty.call(schema, key));
      keys.forEach((key) => known.add(key));
      return { ...group, title: T(group.title), desc: T(group.desc || ""), keys };
    }).filter((group) => group.keys.length);
    const extra = Object.keys(schema).filter((key) => !known.has(key));
    if (extra.length) {
      groups.push({ id: "other", title: T("其他设置"), desc: T("未归类的配置项"), open: true, keys: extra });
    }
    return groups;
  }

  function tagsInnerHtml(key) {
    const items = Array.isArray(settingsState.config[key]) ? settingsState.config[key] : [];
    const chips = items.map((item, index) =>
      '<span class="tag-chip"><span title="' + esc(item) + '">' + esc(item) + "</span>" +
      '<button type="button" class="tag-remove" data-tag-remove="' + esc(key) + '" data-tag-index="' + index + T('" aria-label="移除 ') + esc(item) + '">×</button></span>'
    ).join("");
    return chips +
      '<input type="text" class="tags-input" data-tags-input="' + esc(key) + T('" placeholder="输入后回车或点添加">') +
      '<button type="button" class="tags-add" data-tags-add="' + esc(key) + T('">添加</button>');
  }

  function renderSettingControl(key, meta, value) {
    if (meta.type === "bool") {
      return '<label class="switch"><input type="checkbox" data-bool="' + esc(key) + '"' + (value ? " checked" : "") +
        '><span class="switch-track"><span class="switch-thumb"></span></span><span class="switch-state" data-switch-state="' +
        esc(key) + '">' + (value ? T("已开启") : T("已关闭")) + "</span></label>";
    }
    if (meta.type === "list" && Array.isArray(meta.options) && meta.options.length) {
      const current = Array.isArray(value) ? value : [];
      const labels = Array.isArray(meta.labels) ? meta.labels : [];
      return '<div class="check-group">' + meta.options.map((option, index) => {
        const label = labels[index] != null ? labels[index] : option;
        return '<label class="check-item"><input type="checkbox" data-list-option="' + esc(key) + '" value="' +
          esc(option) + '"' + (current.indexOf(String(option)) >= 0 ? " checked" : "") + "><span>" + esc(label) + "</span></label>";
      }).join("") + "</div>";
    }
    if (meta.type === "list") {
      return '<div class="tags-box" data-tags="' + esc(key) + '">' + tagsInnerHtml(key) + "</div>";
    }
    if (meta.type === "int" || meta.type === "float") {
      let attrs = "";
      if (meta.min != null) attrs += ' min="' + esc(meta.min) + '"';
      if (meta.max != null) attrs += ' max="' + esc(meta.max) + '"';
      attrs += ' step="' + (meta.type === "float" ? "0.1" : "1") + '"';
      return '<input type="number" class="inp" data-number="' + esc(key) + '" value="' +
        esc(value === "" || value == null ? "" : value) + '"' + attrs + ">";
    }
    if (meta.secret) {
      const isSet = Boolean(settingsState.secretSet[key]);
      return '<div class="secret-wrap"><input type="password" class="inp" data-text="' + esc(key) +
        '" value="" placeholder="' + (isSet ? T("已设置，留空保持不变") : T("未设置")) +
        '" autocomplete="new-password"><button type="button" class="secret-toggle" data-secret-toggle="' +
        esc(key) + T('" aria-label="显示或隐藏"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M2.5 12s3.5-6.5 9.5-6.5S21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="2.8"/></svg></button></div>');
    }
    if (Array.isArray(meta.options) && meta.options.length) {
      const labels = Array.isArray(meta.labels) ? meta.labels : [];
      return '<div class="select-wrap"><select class="inp" data-select="' + esc(key) + '">' + meta.options.map((option, index) => {
        const label = labels[index] != null ? labels[index] : option;
        return '<option value="' + esc(option) + '"' + (String(value) === String(option) ? " selected" : "") + ">" + esc(label) + "</option>";
      }).join("") + "</select></div>";
    }
    if (key === "http_status_url") {
      const text = value == null ? "" : String(value);
      return '<div class="detect-wrap"><input type="text" class="inp" data-text="' + esc(key) + '" value="' + esc(text) +
        '" placeholder="' + esc(meta.placeholder || "") + T('"><button type="button" class="btn btn-ghost detect-btn" data-detect-http>自动检测</button></div>') +
        '<div class="detect-result" data-detect-result hidden></div>';
    }
    const text = value == null ? "" : String(value);
    if (/_template$/.test(key) || text.indexOf("\n") >= 0) {
      return '<textarea class="inp" rows="4" data-text="' + esc(key) + '" placeholder="' + esc(meta.placeholder || "") + '">' + esc(text) + "</textarea>";
    }
    return '<input type="text" class="inp" data-text="' + esc(key) + '" value="' + esc(text) + '" placeholder="' + esc(meta.placeholder || "") + '">';
  }

  function renderSettingField(key) {
    const meta = (settingsState.schema || {})[key];
    if (!meta) return "";
    return '<div class="setting-row" data-setting-row="' + esc(key) + '">' +
      '<div class="setting-info"><div class="setting-label">' + esc(meta.description || key) + "</div>" +
      (meta.hint ? '<div class="setting-hint">' + esc(meta.hint) + "</div>" : "") + "</div>" +
      '<div class="setting-control">' + renderSettingControl(key, meta, settingsState.config[key]) + "</div></div>";
  }

  function renderSettings() {
    const groups = settingsGroups();
    const html = groups.map((group) => (
      '<details class="settings-section"' + (group.open ? " open" : "") + ">" +
      '<summary><div><div class="settings-section-title">' + esc(group.title) + "</div>" +
      '<div class="settings-section-desc">' + esc(group.desc || "") + "</div></div>" +
      '<svg class="settings-section-chevron" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg></summary>' +
      '<div class="settings-section-body">' + group.keys.map(renderSettingField).join("") + "</div></details>"
    )).join("");
    $("settingsContent").innerHTML = html || T('<section class="panel" style="margin-top:16px"><div class="empty">暂无可配置项</div></section>');
    updateFieldVisibility();
  }

  function updateFieldVisibility() {
    const schema = settingsState.schema || {};
    const order = (Array.isArray(settingsState.config.channel_order) ? settingsState.config.channel_order : []).map(String);
    document.querySelectorAll("#settingsContent [data-setting-row]").forEach((row) => {
      const key = row.getAttribute("data-setting-row");
      const meta = schema[key] || {};
      const condition = meta.condition;
      const channel = FIELD_CHANNEL[key];
      let visible = true;
      if (channel) {
        // 渠道配置只在「渠道优先级」勾选该渠道时显示；勾选后不再受启用开关的 condition 遮挡。
        visible = order.indexOf(channel) >= 0;
      } else if (condition && typeof condition === "object") {
        visible = Object.keys(condition).every((dep) => settingsState.config[dep] === condition[dep]);
      }
      row.classList.toggle("is-hidden", !visible);
    });
  }

  function syncChannelEnableStates() {
    const order = (Array.isArray(settingsState.config.channel_order) ? settingsState.config.channel_order : []).map(String);
    Object.keys(CHANNEL_FIELDS).forEach((channel) => {
      const enableKey = CHANNEL_FIELDS[channel][0];
      if (!enableKey.endsWith("_enable")) return;
      const on = order.indexOf(channel) >= 0;
      settingsState.config[enableKey] = on;
      const input = document.querySelector('#settingsContent [data-bool="' + enableKey + '"]');
      if (input) input.checked = on;
      const label = document.querySelector('#settingsContent [data-switch-state="' + enableKey + '"]');
      if (label) label.textContent = on ? T("已开启") : T("已关闭");
    });
  }

  function isSettingsDirty() {
    const schema = settingsState.schema || {};
    for (const key of Object.keys(schema)) {
      const meta = schema[key] || {};
      if (meta.secret) {
        if (typeof settingsState.config[key] === "string" && settingsState.config[key] !== "") return true;
        continue;
      }
      if (JSON.stringify(settingsState.config[key]) !== JSON.stringify(settingsState.original[key])) return true;
    }
    return false;
  }

  function updateSaveState() {
    const dirty = settingsState.loaded && isSettingsDirty();
    document.querySelectorAll(".save-settings-btn").forEach((btn) => {
      btn.disabled = !dirty || settingsState.busy;
    });
    const chip = $("settingsDirtyChip");
    if (chip) chip.textContent = !settingsState.loaded ? T("加载中…") : dirty ? T("有未保存的修改") : T("已是最新");
    const footer = $("settingsFooterText");
    if (footer) {
      footer.textContent = !settingsState.loaded ? T("正在加载设置…") : dirty ? T("有未保存的修改，保存后立即生效") : T("所有修改已保存");
      footer.classList.toggle("dirty", dirty);
    }
  }

  function refreshTagsBox(key) {
    const box = document.querySelector('#settingsContent .tags-box[data-tags="' + key + '"]');
    if (box) box.innerHTML = tagsInnerHtml(key);
  }

  function afterSettingsChange() {
    updateFieldVisibility();
    updateSaveState();
  }

  function addTagValue(key, inputEl) {
    const value = String(inputEl && inputEl.value != null ? inputEl.value : "").trim();
    if (!value) return;
    const list = Array.isArray(settingsState.config[key]) ? settingsState.config[key].slice() : [];
    if (list.indexOf(value) < 0) list.push(value);
    settingsState.config[key] = list;
    refreshTagsBox(key);
    const nextInput = document.querySelector('#settingsContent .tags-box[data-tags="' + key + '"] [data-tags-input]');
    if (nextInput) nextInput.focus();
    afterSettingsChange();
  }

  function collectSettingsPayload() {
    const schema = settingsState.schema || {};
    const out = {};
    Object.keys(schema).forEach((key) => {
      const meta = schema[key] || {};
      const value = settingsState.config[key];
      if (meta.secret) {
        if (typeof value === "string" && value !== "") out[key] = value;
        return;
      }
      if (meta.type === "list") {
        let list = Array.isArray(value) ? value.slice() : [];
        if (Array.isArray(meta.options) && meta.options.length) {
          const allowed = meta.options.map((item) => String(item));
          list = list.filter((item) => allowed.indexOf(String(item)) >= 0);
        }
        out[key] = list;
      }
      else if (meta.type === "int" || meta.type === "float") out[key] = value === "" || value == null ? "" : Number(value);
      else out[key] = value == null ? "" : value;
    });
    return out;
  }

  let httpDetecting = false;

  function applyHttpStatusUrl(url) {
    const value = String(url || "").trim();
    if (!value) return;
    settingsState.config.http_status_url = value;
    const input = document.querySelector('#settingsContent [data-text="http_status_url"]');
    if (input) input.value = value;
    afterSettingsChange();
    showToast(T("已填入 ") + value + T("，保存设置后生效"), "ok");
  }

  function renderHttpDetectResult(box, candidates) {
    if (!box) return;
    const list = Array.isArray(candidates) ? candidates : [];
    const found = list.filter((item) => item && item.ok);
    box.hidden = false;
    if (found.length) {
      box.className = "detect-result ok";
      box.innerHTML = T("<div>检测到 ") + found.length + T(" 个可用地址（点击可填入）：</div>") +
        found.map((item) => {
          const url = String(item.url || "");
          const state = item.online === false ? T("（离线）") : T("（在线）");
          const suffix = typeof item.latency_ms === "number" ? " · " + Math.round(item.latency_ms) + " ms" : "";
          return '<button type="button" class="detect-link" data-use-http-url="' + esc(url) + '">' +
            esc(url + state + suffix) + "</button>";
        }).join("");
      return;
    }
    box.className = "detect-result error";
    const triedHosts = [];
    const tried = [];
    list.forEach((item) => {
      if (!item) return;
      if (item.host && triedHosts.indexOf(String(item.host)) < 0) triedHosts.push(String(item.host));
      const port = item.port ? String(item.port) : "";
      if (port && tried.indexOf(port) < 0) tried.push(port);
    });
    const detail = tried.length
      ? (triedHosts.length ? T("（已尝试主机：") + triedHosts.join(T("、")) + T("；端口：") + tried.join(T("、")) + T("）")
        : T("（已尝试端口：") + tried.join(T("、")) + T("）"))
      : "";
    box.textContent = T("未检测到可用的 OneBot HTTP API") + detail +
      T("，请确认协议端已开启 HTTP 服务，或手动填写地址。");
  }

  async function detectOneBotHttp(btn) {
    if (httpDetecting) return;
    const bridge = getBridge();
    if (!bridge || typeof bridge.apiPost !== "function") {
      showBridgeMissing();
      return;
    }
    const control = btn.closest(".setting-control");
    const box = control ? control.querySelector("[data-detect-result]") : null;
    httpDetecting = true;
    const original = btn.textContent;
    btn.disabled = true;
    btn.textContent = T("检测中…");
    if (box) { box.hidden = true; box.textContent = ""; }
    try {
      const res = await bridge.apiPost("dashboard", {
        action: "detect_http",
        token: settingsState.config.http_token || "",
        locale: currentLocale
      });
      if (!res || !res.ok) throw new Error((res && res.error) || T("接口返回异常"));
      const candidates = Array.isArray(res.candidates) ? res.candidates : [];
      const found = candidates.filter((item) => item && item.ok);
      renderHttpDetectResult(box, candidates);
      if (found.length) applyHttpStatusUrl(found[0].url);
      else showToast(T("未检测到可用的 OneBot HTTP API，请确认协议端已开启 HTTP 服务"), "error");
    } catch (err) {
      if (box) {
        box.hidden = false;
        box.className = "detect-result error";
        box.textContent = T("检测失败：") + errorMessage(err);
      }
      showToast(T("检测失败：") + errorMessage(err), "error");
    } finally {
      httpDetecting = false;
      btn.disabled = false;
      btn.textContent = original;
    }
  }

  async function loadSettings(manual) {
    const bridge = getBridge();
    if (!bridge || typeof bridge.apiGet !== "function") {
      showBridgeMissing();
      return;
    }
    if (settingsState.loading) return;
    settingsState.loading = true;
    const reloadBtn = $("btnReloadSettings");
    if (manual && reloadBtn) reloadBtn.disabled = true;
    if (!settingsState.loaded) {
      $("settingsContent").innerHTML = T('<section class="panel" style="margin-top:16px"><div class="empty">正在加载设置…</div></section>');
    }
    try {
      const data = await bridge.apiGet("settings", { locale: currentLocale });
      if (!data || typeof data !== "object" || !data.schema || typeof data.schema !== "object") {
        throw new Error(T("返回数据格式异常"));
      }
      settingsState.schema = data.schema;
      settingsState.config = normalizeConfig(data.schema, data.config || {});
      settingsState.original = deepCopy(settingsState.config);
      settingsState.secretSet = data.secret_set && typeof data.secret_set === "object" ? data.secret_set : {};
      settingsState.loaded = true;
      renderSettings();
      updateSaveState();
      if (manual) showToast(T("设置已重新加载"), "ok");
    } catch (err) {
      settingsState.loaded = false;
      $("settingsContent").innerHTML = T('<section class="panel" style="margin-top:16px"><div class="empty">加载设置失败：') + esc(errorMessage(err)) + "</div></section>";
      updateSaveState();
      showToast(T("加载设置失败：") + errorMessage(err), "error");
    } finally {
      settingsState.loading = false;
      if (reloadBtn) reloadBtn.disabled = false;
    }
  }

  async function saveSettings() {
    if (settingsState.busy || !settingsState.loaded) return;
    if (!isSettingsDirty()) {
      showToast(T("没有需要保存的修改"));
      return;
    }
    const schema = settingsState.schema || {};
    for (const key of Object.keys(schema)) {
      const meta = schema[key] || {};
      if (meta.type === "int" || meta.type === "float") {
        const value = settingsState.config[key];
        if (value === "" || value == null || Number.isNaN(Number(value))) {
          showToast(T("请填写有效数字：") + (meta.description || key), "error");
          return;
        }
      }
    }
    const bridge = getBridge();
    if (!bridge || typeof bridge.apiPost !== "function") {
      showBridgeMissing();
      showToast(T("视图桥接尚未就绪，无法保存设置"), "error");
      return;
    }
    settingsState.busy = true;
    updateSaveState();
    try {
      const res = await bridge.apiPost("settings", { settings: collectSettingsPayload(), locale: currentLocale });
      if (res && res.ok) {
        if (res.settings && typeof res.settings === "object" && res.settings.schema) {
          settingsState.schema = res.settings.schema;
          settingsState.config = normalizeConfig(res.settings.schema, res.settings.config || {});
          settingsState.original = deepCopy(settingsState.config);
          settingsState.secretSet = res.settings.secret_set && typeof res.settings.secret_set === "object" ? res.settings.secret_set : {};
          settingsState.loaded = true;
          renderSettings();
        } else {
          settingsState.loaded = false;
          await loadSettings(false);
        }
        if (res.dashboard && typeof res.dashboard === "object") {
          state.data = res.dashboard;
          state.loaded = true;
          render(res.dashboard);
        } else {
          refresh(false);
        }
        const dropped = res.dropped && typeof res.dropped === "object" ? res.dropped : {};
        const droppedKeys = Object.keys(dropped);
        if (droppedKeys.length) {
          const detail = droppedKeys.map((k) => k + T("：") + dropped[k].join(T("、"))).join(T("；"));
          showToast(T("设置已保存（已忽略不支持的选项 ") + detail + T("）"), "ok");
        } else {
          showToast(T("设置已保存并立即生效"), "ok");
        }
      } else {
        showToast(T("保存失败：") + ((res && res.error) || T("未知错误")), "error");
      }
    } catch (err) {
      showToast(T("保存失败：") + errorMessage(err), "error");
    } finally {
      settingsState.busy = false;
      updateSaveState();
    }
  }

  async function exportSettings() {
    const bridge = getBridge();
    if (!bridge || typeof bridge.apiPost !== "function") {
      showBridgeMissing();
      showToast(T("视图桥接尚未就绪，无法保存设置"), "error");
      return;
    }
    try {
      const res = await bridge.apiPost("dashboard", { action: "export_settings", locale: currentLocale });
      if (!res || !res.ok) throw new Error((res && res.error) || T("接口返回异常"));
      const data = res.export && typeof res.export === "object" ? res.export : null;
      if (!data) throw new Error(T("接口返回异常"));
      const stamp = new Date().toISOString().replace(/[-:]/g, "").replace(/\..+$/, "");
      const blob = new Blob([JSON.stringify(data, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = "watchdog-settings-" + stamp + ".json";
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1500);
      const secrets = Array.isArray(res.excluded_secret_keys) ? res.excluded_secret_keys.length : 0;
      showToast(T(secrets > 0 ? "设置已导出（不含密钥，导入后请重新填写密钥）" : "设置已导出"), "ok");
    } catch (err) {
      showToast(T("导出失败：") + errorMessage(err), "error");
    }
  }

  async function importSettingsFile(file) {
    if (!file) return;
    let parsed;
    try {
      parsed = JSON.parse(await file.text());
    } catch (err) {
      showToast(T("导入失败：文件不是有效的 JSON"), "error");
      return;
    }
    const bridge = getBridge();
    if (!bridge || typeof bridge.apiPost !== "function") {
      showBridgeMissing();
      showToast(T("视图桥接尚未就绪，无法保存设置"), "error");
      return;
    }
    if (settingsState.busy) return;
    settingsState.busy = true;
    updateSaveState();
    showToast(T("正在导入设置…"), "ok");
    try {
      const res = await bridge.apiPost("dashboard", { action: "import_settings", settings: parsed, locale: currentLocale });
      if (!res || !res.ok) {
        showToast(T("导入失败：") + ((res && res.error) || T("接口返回异常")), "error");
        return;
      }
      if (res.settings && typeof res.settings === "object" && res.settings.schema) {
        settingsState.schema = res.settings.schema;
        settingsState.config = normalizeConfig(res.settings.schema, res.settings.config || {});
        settingsState.original = deepCopy(settingsState.config);
        settingsState.secretSet = res.settings.secret_set && typeof res.settings.secret_set === "object" ? res.settings.secret_set : {};
        settingsState.loaded = true;
        renderSettings();
      } else {
        settingsState.loaded = false;
        await loadSettings(false);
      }
      if (res.dashboard && typeof res.dashboard === "object") {
        state.data = res.dashboard;
        state.loaded = true;
        render(res.dashboard);
      } else {
        refresh(false);
      }
      const dropped = res.dropped && typeof res.dropped === "object" ? res.dropped : {};
      const droppedKeys = Object.keys(dropped);
      if (droppedKeys.length) {
        const detail = droppedKeys.map((k) => k + T("：") + dropped[k].join(T("、"))).join(T("；"));
        showToast(T("设置已导入（已忽略不支持的选项 ") + detail + T("）"), "ok");
      } else {
        showToast(T("设置已导入并保存，密钥字段保持原值"), "ok");
      }
    } catch (err) {
      showToast(T("导入失败：") + errorMessage(err), "error");
    } finally {
      settingsState.busy = false;
      updateSaveState();
    }
  }

  function switchView(view) {
    if (view !== "settings" && view !== "dashboard") return;
    settingsState.view = view;
    const isSettings = view === "settings";
    $("viewDashboard").hidden = isSettings;
    $("viewSettings").hidden = !isSettings;
    document.querySelectorAll("[data-tab]").forEach((btn) => {
      const active = btn.getAttribute("data-tab") === view;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-selected", active ? "true" : "false");
    });
    document.querySelectorAll(".dash-only").forEach((el) => { el.hidden = isSettings; });
    document.querySelectorAll(".settings-only").forEach((el) => { el.hidden = !isSettings; });
    const subTitle = $("pageSubTitle");
    if (subTitle) subTitle.textContent = isSettings ? T("· 插件设置") : T("· 状态看板");
    if (isSettings) {
      if (!settingsState.loaded && !settingsState.loading) loadSettings(false);
      else updateSaveState();
    } else if (state.booted) {
      refresh(false);
    }
  }

  async function refresh(manual) {
    if (refreshing) return;
    const bridge = getBridge();
    if (!bridge || typeof bridge.apiGet !== "function") {
      showBridgeMissing();
      return;
    }
    refreshing = true;
    const refreshBtn = $("btnRefresh");
    if (manual && refreshBtn) refreshBtn.disabled = true;
    try {
      const data = await bridge.apiGet("dashboard", { locale: currentLocale });
      if (!data || typeof data !== "object") {
        throw new Error(T("返回数据格式异常"));
      }
      hideNotice();
      render(data);
    } catch (err) {
      if (!state.loaded) {
        showNotice(T("加载看板数据失败：") + errorMessage(err) + T("。请确认插件已启用并重载后再试。"));
        $("targets").innerHTML = T('<div class="panel" style="grid-column:1/-1;margin-top:0"><div class="empty">暂时无法读取看板数据</div></div>');
      } else {
        showNotice(T("刷新失败：") + errorMessage(err) + T("，稍后会自动重试。"), true);
      }
    } finally {
      refreshing = false;
      if (manual && refreshBtn) refreshBtn.disabled = false;
    }
  }

  function showBridgeMissing() {
    showNotice(T("未检测到 AstrBot 视图桥接，请从 AstrBot WebUI 的「插件 → 看门狗 → 状态看板」打开此页面。"), true);
    $("heroChips").innerHTML = T('<span class="chip">等待 AstrBot WebUI 连接</span>');
    if ($("sysUpdated")) $("sysUpdated").textContent = T("等待连接");
    if ($("sysContent")) $("sysContent").innerHTML = T('<div class="sys-empty">等待从 AstrBot WebUI 打开此视图</div>');
    if ($("balanceContent")) $("balanceContent").innerHTML = T('<div class="sys-empty">等待从 AstrBot WebUI 打开此视图</div>');
    if ($("usageContent")) $("usageContent").innerHTML = T('<div class="sys-empty">等待从 AstrBot WebUI 打开此视图</div>');
    $("targets").innerHTML = '<div class="panel" style="grid-column:1/-1;margin-top:0"><div class="empty">' +
      '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="4" width="18" height="14" rx="2.5"/><path d="M8 21h8M12 18v3"/></svg>' +
      T("请从 AstrBot WebUI 中打开此视图</div></div>");
    $("events").innerHTML = T('<div class="empty">等待视图桥接就绪</div>');
    if ($("settingsContent")) {
      $("settingsContent").innerHTML = T('<section class="panel" style="margin-top:16px"><div class="empty">请从 AstrBot WebUI 中打开此视图</div></section>');
    }
  }

  function waitForBridge(timeoutMs) {
    return new Promise((resolve) => {
      const started = Date.now();
      (function check() {
        const bridge = getBridge();
        if (bridge && typeof bridge.apiGet === "function") {
          resolve(bridge);
          return;
        }
        if (Date.now() - started >= timeoutMs) {
          resolve(null);
          return;
        }
        setTimeout(check, 60);
      })();
    });
  }

  function actionSuccessText(payload, res) {
    if (payload.action === "probe") {
      return T("探测 ") + (res.target || payload.target || "") + T("：") +
        (res.online ? T("在线") : T("离线")) +
        (typeof res.elapsed_ms === "number" ? T("（") + Math.round(res.elapsed_ms) + T(" ms）") : "");
    }
    if (payload.action === "ack") {
      const acked = Array.isArray(res.acked) ? res.acked : [];
      return acked.length ? T("已确认告警：") + acked.join(T("、")) : T("当前没有离线目标需要确认");
    }
    if (payload.action === "mute") {
      return T("已静默 ") + (res.minutes != null ? res.minutes : payload.minutes) + T(" 分钟") +
        (payload.target ? T("（") + payload.target + T("）") : T("（全部目标）"));
    }
    if (payload.action === "test") return T("测试告警已发送");
    if (payload.action === "test_channel") {
      return T("渠道「") + channelLabel(payload.channel) + T("」测试发送成功");
    }
    if (payload.action === "run_cycle") return T("已完成一轮探活");
    if (payload.action === "refresh_balance") return T("模型余额已刷新");
    if (payload.action === "refresh_usage") return T("Token 用量已刷新");
    return T("操作完成");
  }

  async function runAction(act, btn) {
    if (act === "refresh") {
      await refresh(true);
      return;
    }
    if (act === "reload_settings") {
      await loadSettings(true);
      return;
    }
    if (act === "save_settings") {
      await saveSettings();
      return;
    }
    if (act === "export_settings") {
      await exportSettings();
      return;
    }
    if (act === "import_settings") {
      const input = $("importSettingsFile");
      if (input) input.click();
      return;
    }
    if (state.busy) return;
    const bridge = getBridge();
    if (!bridge || typeof bridge.apiPost !== "function") {
      showBridgeMissing();
      showToast(T("视图桥接尚未就绪，无法执行操作"), "error");
      return;
    }
    const payload = { action: act, locale: currentLocale };
    if (btn && btn.dataset.target) payload.target = btn.dataset.target;
    if (btn && btn.dataset.minutes) payload.minutes = Number(btn.dataset.minutes);
    if (btn && btn.dataset.channel) payload.channel = btn.dataset.channel;
    state.busy = true;
    if (btn) {
      btn.classList.add("is-busy");
      btn.disabled = true;
    }
    try {
      const res = await bridge.apiPost("dashboard", payload);
      if (res && res.ok) {
        if (payload.action === "test_channel" && res.delivered === false) {
          showToast(T("渠道「") + channelLabel(payload.channel) + T("」测试失败，请检查配置与网络"), "error");
        } else {
          showToast(actionSuccessText(payload, res), "ok");
        }
        if (act === "run_cycle" && res.dashboard && typeof res.dashboard === "object") {
          hideNotice();
          render(res.dashboard);
        } else {
          await refresh(true);
        }
      } else {
        showToast(T("操作失败：") + ((res && res.error) || T("未知错误")), "error");
      }
    } catch (err) {
      showToast(T("操作失败：") + errorMessage(err), "error");
    } finally {
      state.busy = false;
      if (btn) {
        btn.classList.remove("is-busy");
        btn.disabled = false;
      }
    }
  }

  document.addEventListener("click", (event) => {
    const tabBtn = event.target && event.target.closest ? event.target.closest("[data-tab]") : null;
    if (tabBtn) {
      event.preventDefault();
      switchView(tabBtn.getAttribute("data-tab"));
      return;
    }
    const btn = event.target && event.target.closest ? event.target.closest("[data-act]") : null;
    if (!btn) return;
    event.preventDefault();
    runAction(btn.dataset.act, btn);
  });

  $("settingsContent").addEventListener("change", (event) => {
    const el = event.target;
    if (!el || !el.getAttribute) return;
    const boolKey = el.getAttribute("data-bool");
    if (boolKey) {
      settingsState.config[boolKey] = Boolean(el.checked);
      const label = el.closest(".switch") ? el.closest(".switch").querySelector("[data-switch-state]") : null;
      if (label) label.textContent = el.checked ? T("已开启") : T("已关闭");
      afterSettingsChange();
      return;
    }
    const listKey = el.getAttribute("data-list-option");
    if (listKey) {
      const option = el.value;
      const list = Array.isArray(settingsState.config[listKey]) ? settingsState.config[listKey].slice() : [];
      const idx = list.indexOf(option);
      if (el.checked && idx < 0) list.push(option);
      if (!el.checked && idx >= 0) list.splice(idx, 1);
      settingsState.config[listKey] = list;
      if (listKey === "channel_order") {
        // 勾选/取消渠道优先级时同步对应渠道的启用开关：勾选即启用，取消即停用。
        syncChannelEnableStates();
      }
      afterSettingsChange();
      return;
    }
    const selectKey = el.getAttribute("data-select");
    if (selectKey) {
      settingsState.config[selectKey] = el.value;
      afterSettingsChange();
      return;
    }
    const numberKey = el.getAttribute("data-number");
    if (numberKey) {
      settingsState.config[numberKey] = el.value === "" ? "" : Number(el.value);
      afterSettingsChange();
    }
  });

  $("settingsContent").addEventListener("input", (event) => {
    const el = event.target;
    if (!el || !el.getAttribute) return;
    const textKey = el.getAttribute("data-text");
    if (textKey) {
      settingsState.config[textKey] = el.value;
      updateSaveState();
    }
  });

  $("settingsContent").addEventListener("keydown", (event) => {
    const el = event.target;
    if (!el || !el.getAttribute) return;
    const key = el.getAttribute("data-tags-input");
    if (key && event.key === "Enter") {
      event.preventDefault();
      addTagValue(key, el);
    }
  });

  $("settingsContent").addEventListener("click", (event) => {
    const target = event.target && event.target.closest
      ? event.target.closest("[data-tag-remove],[data-tags-add],[data-secret-toggle],[data-detect-http],[data-use-http-url]")
      : null;
    if (!target) return;
    event.preventDefault();
    if (target.hasAttribute("data-detect-http")) {
      detectOneBotHttp(target);
      return;
    }
    const useUrl = target.getAttribute("data-use-http-url");
    if (useUrl) {
      applyHttpStatusUrl(useUrl);
      return;
    }
    const removeKey = target.getAttribute("data-tag-remove");
    if (removeKey) {
      const index = Number(target.getAttribute("data-tag-index"));
      const list = Array.isArray(settingsState.config[removeKey]) ? settingsState.config[removeKey].slice() : [];
      if (index >= 0 && index < list.length) list.splice(index, 1);
      settingsState.config[removeKey] = list;
      refreshTagsBox(removeKey);
      afterSettingsChange();
      return;
    }
    const addKey = target.getAttribute("data-tags-add");
    if (addKey) {
      const box = target.closest(".tags-box");
      addTagValue(addKey, box ? box.querySelector("[data-tags-input]") : null);
      return;
    }
    const secretKey = target.getAttribute("data-secret-toggle");
    if (secretKey) {
      const wrap = target.closest(".secret-wrap");
      const input = wrap ? wrap.querySelector("input") : null;
      if (input) input.type = input.type === "password" ? "text" : "password";
    }
  });

  const importSettingsInput = $("importSettingsFile");
  if (importSettingsInput) {
    importSettingsInput.addEventListener("change", (event) => {
      const el = event.target;
      const file = el && el.files && el.files[0] ? el.files[0] : null;
      if (el) el.value = "";
      importSettingsFile(file);
    });
  }

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && state.booted && !state.busy) refresh(false);
  });

  function startAutoRefresh() {
    if (refreshTimer) clearInterval(refreshTimer);
    refreshTimer = setInterval(() => {
      if (!document.hidden && !state.busy && state.booted) refresh(false);
    }, 10000);
  }

  async function boot() {
    if (state.booted) return;
    const bridge = await waitForBridge(12000);
    if (!bridge) {
      state.booted = true;
      showBridgeMissing();
      return;
    }
    try {
      let readyContext = null;
      if (typeof bridge.ready === "function") {
        readyContext = await Promise.race([
          bridge.ready(),
          new Promise((resolve) => setTimeout(() => resolve(null), 2500))
        ]);
      }
      const initialLocale = typeof bridge.getLocale === "function"
        ? bridge.getLocale()
        : (readyContext && readyContext.locale) || "zh-CN";
      applyLocale(initialLocale);
      if (typeof bridge.onContext === "function") {
        bridge.onContext((ctx) => {
          if (ctx && ctx.locale) applyLocale(ctx.locale);
        });
      }
    } catch (err) {
      // 即使 ready() 异常也继续尝试拉数据，真正的错误会在 refresh 中提示。
      applyLocale(typeof bridge.getLocale === "function" ? bridge.getLocale() : "zh-CN");
    }
    state.booted = true;
    await refresh(false);
    startAutoRefresh();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot, { once: true });
  } else {
    boot();
  }
})();
