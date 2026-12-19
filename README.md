# 🔭 QQ 看门狗 · astrbot_plugin_qq_watchdog [![AstrBot](https://img.shields.io/badge/AstrBot-4.30.0%2B-27a7d8)](https://github.com/AstrBotDevs/AstrBot) [![Release](https://img.shields.io/github/v/release/listensu/astrbot_plugin_qq_watchdog?color=27a7d8&label=Release)](https://github.com/listensu/astrbot_plugin_qq_watchdog/releases/latest) [![Stars](https://img.shields.io/github/stars/listensu/astrbot_plugin_qq_watchdog?style=flat&color=e9b949)](https://github.com/listensu/astrbot_plugin_qq_watchdog/stargazers) [![License: AGPL-3.0](https://img.shields.io/badge/License-AGPL--3.0-blue.svg)](https://opensource.org/licenses/AGPL-3.0) ![Python Version](https://img.shields.io/badge/Python-3.10%2B-blue) [![PRs Welcome](https://img.shields.io/badge/PRs-Welcome-brightgreen)](https://github.com/listensu/astrbot_plugin_qq_watchdog/issues) [![Last Commit](https://img.shields.io/github/last-commit/listensu/astrbot_plugin_qq_watchdog)](https://github.com/listensu/astrbot_plugin_qq_watchdog/commits/master)

[**下载最新 zip / 查看 Release →**](https://github.com/listensu/astrbot_plugin_qq_watchdog/releases/latest)

为 AstrBot 提供机器人上线状态监控与掉线告警。周期性探活被监控的 QQ（OneBot v11 / `aiocqhttp`）协议端，用状态机判定掉线与恢复，再通过邮件、平台会话或 Webhook 把告警送到管理员手里。判定不靠一次 ping 不通就报警：连续失败阈值、告警冷却、静默时段和消息心跳兜底都做了，避免一次网络抖动半夜把你叫醒。

## ✨ 能做什么

| 你想做的事 | QQ 看门狗如何帮你 |
| --- | --- |
| 机器人掉线后第一时间知道 | 三种探活方式自动降级：平台实例 `get_status` → 协议端 HTTP `/get_status` → 消息心跳；连续失败 3 次才判掉线 |
| 别被一次网络抖动吵醒 | 状态机防抖（ONLINE→SUSPECT→OFFLINE→RECOVERING→ONLINE）+ 告警冷却 600s + 静默时段 + `/wd_mute` |
| 挂了之后确实能收到通知 | 邮件 / Webhook / 平台会话三渠道，按序降级或并行广播，单渠道失败自动重试并切下一个 |
| 某个渠道老失败别拖累告警 | 渠道熔断：同一渠道连续失败达阈值（默认 3 次）后临时跳过（默认 300s），到期放行一次试探；`/wd_test` 仍可强制验证 |
| Webhook 直接接群机器人 | `webhook_type` 可选通用 JSON / 企业微信 / 钉钉 / 飞书 / Bark / PushPlus / Server酱；群机器人填了 `webhook_secret` 自动加签 |
| 多目标同时掉线别刷屏 | `aggregate_alerts`（默认开）：同一轮探活内 2 个及以上目标同时离线/恢复合并为一条汇总告警 |
| 告警太多想先确认一下 | `/wd_ack [目标\|all]`（或告警按钮「确认」）：停止该目标的持续提醒与升级，恢复后自动清除；未确认超 `escalate_after` 秒发一次升级通知到 `escalate_channels` |
| 想看可用率、抓诊断 | `/wd_report [天数]` 输出可用率 / MTTR / MTBF / 最差一天；`/wd_diag` 输出脱敏诊断包；WebUI 插件页还有「状态看板」视图 |
| 告警消息带按钮 | 平台渠道（QQ 官方）的告警附「确认 / 立即探测 / 静默1小时」按钮；其他平台与 aiocqhttp 显示 fallback 文字指令 |
| 群活跃度 / 账号登录态 | 可选 `check_login_info`（OneBot `get_login_info` 复核登录态）与 `watch_groups` + `group_idle_timeout`（群长时间无消息判失败） |
| 通知渠道自己也挂了 | 全渠道失败时告警落盘到 `state.json` 的未送达队列，按间隔自动退避重试（最长 24 小时），恢复后优先补发，也可 `/wd_resend` 手动补发，不会丢事件 |
| 掉线拖很久也不忘提醒 | 配置 `repeat_alert_interval`（默认 0 关闭）：持续离线时每隔该时长再发一次提醒，附已持续离线时长；静默期不补提醒 |
| 反复掉线又恢复别刷屏 | 抖动抑制 `flap_window` + `flap_hits`：窗口内反复掉线达到次数只发一条「抖动」告警并抑制恢复，稳定在线满一个窗口后再发恢复 |
| 每天自动给你一份日报 | `daily_summary_enable` + `daily_summary_time`（默认 08:00）：每天到点经现有渠道发一次昨日与近 7 天可用率/掉线摘要 |
| 升级链不止一级 | `escalate_stages` 可配多级（如 `300:webhook`、`900:email,webhook,platform`），按未确认持续时长逐级扩大通知范围；任一级确认即停止 |
| 顺便看住其他服务 | `service_targets`：`名称=http://host/path` 或 `名称=tcp://host:port`，与平台目标共用状态机、告警、统计与报告 |
| 机器人被移出群/被禁言 | `check_group_events`：基于 `http_status_url` 查群列表与成员信息，产生被移出群/群解散、被禁言及恢复事件告警（首次只建基线） |
| 推送渠道更多选择 | `webhook_type` 增加 Discord / Slack / Telegram / Gotify / ntfy，加上原有个人预设共 12 种 |
| 模板按事件分别定制 | 新增 `repeat_template` / `escalate_template` / `flap_template` / `aggregate_template`，`/wd_check` 自动校验未知占位符 |
| 检查配置是否填对 | `/wd_check` 一站式自检：平台目标能否解析、服务目标格式、渠道必填项、模板占位符、升级链/静默/摘要时间格式、QQ 官方平台会话群缓存（`scene="group"` / `msg_id`） |
| 备份与迁移 | `/wd_export` 把状态、统计、事件（最近 50 条）与非敏感设置导出为脱敏 JSON 到 `exports/` |
| 接监控大盘 | `GET /astrbot_plugin_qq_watchdog/metrics` 输出 Prometheus 文本指标（状态、失败连击、今日掉线/离线秒数、7 天可用率、未送达、熔断） |
| 看板不只是看 | WebUI 状态看板采用深色卡片布局（概览横幅 + 统计卡 + 目标卡 + 事件列表），带操作按钮：立即探测、确认、静默 1h、立即探活一轮、发送测试告警（`POST dashboard`），并已修复桥接脚本加载时序保证按钮可用 |
| 恢复了也告诉我一声 | 连续 2 次成功判恢复，走同一分发器发恢复通知 |
| 排查「到底是不是真挂了」 | `/wd_probe` 立即跑一次真实探活，输出判定方式、耗时、失败原因、状态机状态与渠道健康 |
| 想回看掉了多少次、每次多久 | `/wd_history [条数]` 看最近掉线/恢复事件；`/wd_stats` 看今日与近 7 天掉线次数、累计/最长离线、平均恢复耗时；`/wd_status` 显示今日掉线与未送达条数 |
| 多机器人实例别认错 / 一起监控 | `watch_target` 可填适配器类型名或实例 ID 并自动解析；`watch_targets` 列表可配多个目标，各自独立状态机、独立告警、独立统计 |
| 不知道填哪个实例 | `/wd_list` 列出当前已加载的平台实例 ID 与适配器类型，并标出当前监控项；`/wd_probe [目标]` 可单独诊断某个目标 |
| 配置时不想编辑 JSON | 扁平字段 + 条件显示：打开渠道开关才展开它的参数，授权码字段掩码 |
| 留下可审计的记录 | `state.json` 存状态快照、最近 100 条事件、未送达队列、按天统计；会话绑定走官方 KV 存储 |
| 确认自己填的授权码对不对 | 用户输入的值按 MD5 存放为指纹，`/wd_code <值>` 比对，只显示摘要前 8 位、不回显也不落盘原值 |

> **第一次用？** 装好插件后只需两件事：确认 `watch_target`（一般保持默认 `aiocqhttp` 即可，多实例环境用 `/wd_probe` 核对解析出的实例 ID），再在 WebUI 里打开一个告警渠道并填好参数（推荐邮件，三步就能配好）。然后 `/wd_test email` 验证送达、`/wd_status` 看当前状态。其余阈值都有可用默认值，不需要额外改。

## 📑 目录

- [📢 通知](#-通知)
- [🛠️ 第一次使用](#️-第一次使用)
- [🔍 三种探活方式](#-三种探活方式)
- [🖥️ WebUI 配置界面](#️-webui-配置界面)
- [📡 多渠道告警](#-多渠道告警)
- [🔒 安全建议](#-安全建议)
- [⚠️ 兼容性](#️-兼容性)
- [📝 使用指令](#-使用指令)
- [📂 数据文件](#-数据文件)
- [🧪 自测](#-自测)
- [❓ 常见问题](#-常见问题)
- [📜 更新日志](#-更新日志)
- [✨ Star](#star)
- [📄 许可证](#-许可证)

## 📢 通知

> [!IMPORTANT]
> **从旧版（v1.0 之前）升级，请先记录渠道参数再重载插件。**
>
> 旧版把渠道塞在嵌套 `channels` 里；AstrBot 会在插件实例化前按新 `_conf_schema.json` 规范化配置，并删掉 schema 之外的 `channels` 键，旧值不会自动保留。升级后按「WebUI 配置界面」的扁平字段重填一次即可，全新安装不受影响，数据文件也无需迁移。

自 `1.2.0` 起，持久化始终写入 `StarTools.get_data_dir(self.name)` 返回的插件数据目录（`data/plugin_data/astrbot_plugin_qq_watchdog/`），不再写入插件自身目录；已有 `state.json` 位置不变，升级无需手工搬文件。

## 🛠️ 第一次使用

### 安装

在 AstrBot WebUI → 插件市场搜索 `astrbot_plugin_qq_watchdog`（若已上架）；或手动把整个目录放进 `data/plugins/`，目录名必须是 `astrbot_plugin_qq_watchdog`：

```
data/plugins/astrbot_plugin_qq_watchdog/
├── main.py                  # 主类：周期任务、命令、告警渲染、生命周期
├── state_machine.py           # 状态机 ONLINE→SUSPECT→OFFLINE→RECOVERING→ONLINE
├── probe.py                  # 三方式探活降级 + 超时控制
├── dispatcher.py              # 按序降级 / 并行广播、重试、去重
├── store.py                   # 状态/事件/未送达告警/统计/元数据持久化
├── group_watch.py             # 群事件检测（被移出群 / 被禁言）
├── i18n.py                    # zh-CN / en-US 告警与回复模板
├── metadata.yaml
├── _conf_schema.json          # WebUI 配置表单
├── requirements.txt
├── logo.png
├── .astrbot-plugin/i18n/     # zh-CN.json / en-US.json（WebUI 配置文案翻译）
├── views/status/index.html   # WebUI 插件视图「状态看板」（深色卡片布局 + bridge 延迟等待 + 操作按钮）
├── notifiers/
│   ├── base.py                #   抽象接口 async send(title, text) -> bool
│   ├── platform.py            #   context.send_message（UMO 会话）
│   ├── email.py               #   SMTP（aiosmtplib，SSL / STARTTLS）
│   └── webhook.py             #   通用 Webhook（httpx POST JSON）
├── scripts/build_zip.py      # 按白名单打包发布 zip（CI 与本地共用）
└── tests/                    # 139 条单测
```

网页端安装：WebUI → 插件管理 → 上传压缩包，选 `astrbot_plugin_qq_watchdog.zip`（顶层目录为 `astrbot_plugin_qq_watchdog/`，22 个文件，含 `group_watch.py` 与 `views/status/index.html`），Release 页面挂的是同一份 zip。装完重启 AstrBot 或在 WebUI 里「重载插件」。

`requirements.txt` 声明 `aiohttp` / `httpx` / `aiosmtplib`；AstrBot 主环境通常已带前两个，启用邮件渠道需要 `aiosmtplib`。

### 三步配好邮件

1. 打开配置里的 `① 邮件渠道：启用开关` → 下方自动展开邮件参数。
2. 填 `smtp.qq.com`（QQ 邮箱）/ `smtp.163.com`（163 邮箱）、端口 465 并开启 SSL（或 587 并关闭 SSL 走 STARTTLS）、邮箱账号、**授权码**（邮箱网页端生成，不是登录密码）、收件人（多个用英文逗号分隔）。
3. 保存并关闭 → `/wd_test email` 验证真实送达，留意**垃圾邮件箱**。

> 授权码在 WebUI 掩码显示，但明文保存在框架配置文件 `data/config/astrbot_plugin_qq_watchdog_config.json`，提交仓库或截图前先检查。

## 🔍 三种探活方式

探活按优先级自动降级，三种方式都不需要协议端支持扩展 API：

| 探活方式 | 前置条件 | 说明 |
| --- | --- | --- |
| 平台实例 `get_status` | 平台实例已加载 | 首选；`watch_target` 解析到实际实例 ID 后调用 |
| HTTP `/get_status` | 填 `http_status_url`（如 `http://127.0.0.1:5700/get_status`） | 可选的第二方式 |
| 消息心跳 | 有消息流过被监控端 | 兜底：超过 `heartbeat_timeout` 没消息视为可疑 |
| 账号登录态（可选） | `check_login_info=true` 且填了 `http_status_url` | 基础探活 OK 后再调 OneBot `get_login_info`，取不到登录账号判异常 |
| 群活跃度（可选） | `watch_groups` + `group_idle_timeout>0` | 关注的群超过该秒数无新消息判失败；首次观察先记基线不误报 |

```
探活成功 ──► ONLINE ──连续失败达阈值──► SUSPECT ──► OFFLINE（发下线告警）
                                                        │
                          连续成功达阈值 ◄── RECOVERING ◄──┘（发恢复通知）
```

| 参数 | 默认 | 含义 |
| --- | --- | --- |
| `probe_interval` | 30s | 探活周期；首条告警时间 ≈ 周期 × 连续失败阈值 |
| `offline_threshold` | 3 | 连续失败多少次判掉线（防抖） |
| `online_threshold` | 2 | 连续成功多少次判恢复 |
| `alert_cooldown` | 600s | 告警后这段时间内重复失败只记录、不重复打扰 |
| `repeat_alert_interval` | 0（关） | 持续离线提醒间隔；大于 0 时 OFFLINE 期间每隔该秒数发一次带已离线时长的提醒 |
| `heartbeat_timeout` | 120s | 没收到被监控端消息超过此时长视为可疑；0 = 禁用 |
| `probe_timeout` | 5s | 单次网络请求最长等待 |
| `quiet_hours` | 空 | 如 `23:00-07:00`；`quiet_urgent_exception=true` 时掉线告警视为紧急仍发送 |

告警正文含事件、被监控端、本地时间、失败原因、连续失败次数、建议操作，模板可在配置里改，支持 zh-CN / en-US。

## 🖥️ WebUI 配置界面

WebUI → 插件管理 → QQ 看门狗 → 插件配置。配置采用**扁平字段 + 条件显示**：每个渠道一个启用开关，打开后才显示它的参数字段，不需要编辑任何 JSON。

### 渠道开关与参数

| 配置 | 默认 | 说明 |
| --- | --- | --- |
| `email_enable` / `email_smtp_host` / `email_smtp_port` | 关 / 空 / 465 | 邮件开关、服务器、端口 |
| `email_use_ssl` | `true` | 开 = SSL(465)；关 = STARTTLS(587)，端口要对应 |
| `email_username` / `email_password` / `email_sender` / `email_recipients` | 空 | 账号、授权码（掩码）、发件人（留空同账号）、收件人 |
| `webhook_enable` / `webhook_url` / `webhook_secret` | 关 / 空 / 空 | Webhook 开关、地址、签名密钥 |
| `webhook_type` | `generic` | `generic` / `wecom` / `dingtalk` / `feishu` / `bark` / `pushplus` / `serverchan` / `discord` / `slack` / `telegram` / `gotify` / `ntfy`；群机器人填 `webhook_secret` 自动加签；bark 的 secret 填设备 key，pushplus 的 secret 填 token，serverchan 把 SendKey 写进 URL；telegram 的 secret 填 chat_id，gotify 的 secret 作 X-Gotify-Key，ntfy 直接 POST 纯文本到 topic URL |
| `platform_enable` / `platform_channel` / `platform_umo` | 关 / `webchat` / 空 | 平台会话开关、目标平台、会话标识 |
| `channel_order` | `["email","webhook","platform"]` | 按序降级顺序 |
| `dispatch_mode` / `channel_retries` | `sequential` / 2 | 分发策略、单渠道重试次数 |
| `channel_breaker_threshold` / `channel_breaker_cooldown` | 3 / 300 | 单渠道连续失败达阈值后熔断跳过（秒）；阈值 0=关闭熔断 |
| `escalate_after` / `escalate_channels` | 0 / `["webhook","platform"]` | 单级升级：掉线持续超该秒数仍未 `/wd_ack` 时发一次升级通知到指定渠道；0=关闭 |
| `escalate_stages` | `[]` | 多级升级链（每项 `延迟秒数:渠道1,渠道2`），非空时覆盖上面的单级配置，按延迟逐级升级 |
| `aggregate_alerts` | `true` | 同轮 2 个及以上目标同时离线/恢复合并为一条汇总告警 |
| `flap_window` / `flap_hits` | 0 / 3 | 抖动抑制：窗口内反复掉线达次数只发一条抖动告警并抑制恢复；`flap_window=0` 关闭 |
| `daily_summary_enable` / `daily_summary_time` | `false` / `08:00` | 每日定时摘要开关与发送时间（HH:MM） |

### 监控与判定

| 配置 | 默认 | 说明 |
| --- | --- | --- |
| `enabled` | `true` | 后台监控总开关，也可用 `/wd_on` `/wd_off` |
| `watch_target` | `aiocqhttp` | 适配器类型名或平台实例 ID；填错会导致误判下线，用 `/wd_probe` 核对解析值 |
| `watch_targets` | `[]` | 多目标监控列表（可选）：每项一个实例 ID 或适配器类型名，各自独立状态机/告警/统计；非空时覆盖 `watch_target`，首项为主目标 |
| `probe_interval` / `probe_timeout` | 30 / 5 | 探活周期、单次超时（秒） |
| `offline_threshold` / `online_threshold` | 3 / 2 | 判掉线 / 判恢复的连续次数 |
| `alert_cooldown` / `heartbeat_timeout` | 600 / 120 | 告警冷却、心跳兜底超时（秒） |
| `repeat_alert_interval` / `undelivered_retry_interval` | 0 / 300 | 持续离线提醒间隔（0=关闭）；未送达告警自动补发的退避基础间隔（0=不自动，仍可 `/wd_resend`） |
| `http_status_url` | 空 | 协议端 HTTP `/get_status` 地址，可选（也是登录态/群活跃度检查的基础地址） |
| `check_login_info` / `watch_groups` / `group_idle_timeout` | `false` / `[]` / 0 | 登录态复核、群活跃度关注的群号、群无消息超时（0=关闭） |
| `service_targets` | `[]` | 通用服务探活目标：每项 `名称=http://host/path` 或 `名称=tcp://host:port`；共用状态机/告警/统计 |
| `check_group_events` | `false` | 群事件检测：机器人被移出关注群/群解散、在群内被禁言时发专项告警（基于 `http_status_url` 同基础地址） |

### 告警与高级

| 配置 | 默认 | 说明 |
| --- | --- | --- |
| `quiet_hours` / `quiet_urgent_exception` | 空 / `true` | 静默时段（支持多段如 `23:00-07:00,12:00-13:30`）；掉线告警是否作为紧急例外 |
| `quiet_weekdays` / `quiet_dates` | `[]` / `[]` | 静默时段只在指定星期生效（留空=每天）；`quiet_dates` 指定全天静默日期（如 `12-25`、`2027-01-01`） |
| `alert_template` / `recover_template` | 内置模板 | 占位符 `{event} {target} {time} {reason} {failures} {action} {duration} {flap_count} {flap_window} {level}` |
| `repeat_template` / `escalate_template` / `flap_template` | 空=内置 | 分别定制持续离线提醒、升级通知、抖动告警正文；空串使用内置文案 |
| `aggregate_template` | 空=内置 | 多目标汇总模板，占位符 `{time} {lines} {n} {event}` |
| `admins_only` | `true` | 命令仅管理员可用 |

> `_conf_schema.json` 除官方通用字段外还用了 `condition`、`placeholder`、顶层 `min`/`max`、普通项 `collapsed`，这些已用 v4.30.5 WebUI 源码核实支持，但官方文档未列，跨版本升级时需复核。

### UMO 与会话绑定

平台会话渠道用 `/wd_bind webchat` 把当前会话的 UMO 记下来。绑定信息走官方 KV 存储（key `watchdog.bindings`），首次启动会把旧 `state.json` 里的绑定自动迁移过去。官方 `send-message.html` 提醒：群消息的 `session_id` 会随隔离对话（`unique_session`）开关改变格式，所以绑定时会记录一份开关快照；之后开关变化，发送前会记 WARNING 提示重新 `/wd_bind`。长期绑定优先用私聊会话，**不要把裸群号当发送目标**。

## 📡 多渠道告警

| 渠道 | 必填参数 | 限制 / 备注 |
| --- | --- | --- |
| 邮件（推荐） | SMTP 服务器、端口、邮箱账号、授权码、收件人 | SSL 用 465，STARTTLS 用 587；授权码自动掩码，不是登录密码 |
| Webhook | 地址 | 可对接企业微信/钉钉/飞书机器人或任意接收 POST JSON 的服务；签名密钥可选 |
| 平台会话 | 目标平台 + UMO（或用 `/wd_bind` 绑定） | `webchat` 与 `qq_official` 均可用；v4.30.5 的 `qq_official` 已支持主动推送（私聊直接可推；群聊需先收到过该群消息并受官方主动消息配额限制），见下方说明 |

**平台会话与 QQ 官方机器人**：AstrBot v4.30.5 的 `qq_official` / `qq_official_webhook` 适配器已实现主动推送（`send_by_session`，`meta().support_proactive_message=True`）。私聊（C2C）可直接推送；群聊需要机器人先在该群收到过消息（适配器缓存 `scene="group"` / `msg_id`），否则适配器会跳过发送；群主动推送还受 QQ 开放平台对该机器人的主动消息权限与配额限制。另外 `context.send_message()` 的返回值只表示“找到匹配平台”，适配器跳过时仍可能返回 True，因此请用 `/wd_test platform` 实测送达，并保留邮件/Webhook 作为兜底渠道。`/wd_check` 会检查该渠道：未绑定会话、UMO 格式错误、实例未加载，以及群会话是否已缓存 `scene="group"` / `msg_id`（私聊无需缓存；`scene="group"` 且适配器允许群主动推送时不强制要求 `msg_id`）。

`channel_order` 决定按序降级的顺序（同名自动去重）；`dispatch_mode` 可选 `sequential`（首个成功即停，推荐）/ `parallel`（并行广播）；`channel_retries` 控制单渠道失败重试次数。

**渠道熔断**：单渠道连续失败达到 `channel_breaker_threshold`（默认 3）次后，自动告警会临时跳过该渠道 `channel_breaker_cooldown` 秒（默认 300s），直接降级到下一渠道；到期后放行一次试探，成功清零、失败再次熔断。`/wd_test` 手动测试不受熔断限制。

**Webhook 预设**：`webhook_type=wecom` 企业微信群机器人、`dingtalk` 钉钉自定义机器人（`webhook_secret` 非空时 URL 追加 `timestamp`+`sign`）、`feishu` 飞书自定义机器人（`webhook_secret` 非空时 body 追加 `timestamp`+`sign`）、`bark` / `pushplus` / `serverchan` 个人推送、`discord`（`content`）、`slack`（`text`）、`telegram`（`text`，`secret` 填 `chat_id`）、`gotify`（`title/message`，`secret` 作 `X-Gotify-Key`）、`ntfy`（纯文本 POST 到 topic URL）；`generic` 维持通用 `{"title","text"}`（`secret` 作 Bearer 头）。

**渠道启用但必填参数缺失**时发送会自动跳过并记 WARNING，`/wd_status` 显示 `⚠️配置不全:...`，`/wd_test` 会直接列出缺失项。全渠道失败时告警落盘到 `state.json` 的未送达队列，不会丢事件。

## 🔒 安全建议

1. **别把 `admins_only` 关掉**，除非你确定群里没有乐子人——`/wd_off` 可以直接停掉监控。
2. 邮件授权码在 WebUI 掩码显示，但**明文保存在框架配置文件** `data/config/astrbot_plugin_qq_watchdog_config.json`；提交仓库或截图前先检查。
3. **不要只配平台会话一个渠道**：`qq_official` 群主动推送需要已缓存群消息场景且受官方配额限制，`context.send_message()` 在适配器跳过时仍可能返回 True，插件无法感知。至少配一个邮件或 Webhook 兜底，并用 `/wd_test platform` 实测。
4. 收件人先填自己的邮箱测试，再扩散；告警模板里不要贴敏感信息。
5. 全渠道失败会落盘未送达告警，定期检查 `state.json` 的 `undelivered` 队列。
6. 插件自身持久化只保留授权码的 MD5 指纹（`watchdog.secret_fingerprint`），不写原值；但**框架配置文件里的明文授权码由 `AstrBotConfig.save_config()` 决定，插件无法加密**，提交仓库或截图前请自行检查。`secret: true` 只是 WebUI 显示掩码。

## ⚠️ 兼容性

需要 **AstrBot 4.30.0 或更新版本**（在 4.30.5 上验证），Python 3.10+。被监控端默认是 `aiocqhttp`（OneBot v11）。网络请求全部走异步库（`aiohttp` / `httpx` / `aiosmtplib`），不引入 `requests`。

AstrBot v4.30.5 的多机器人体系里，`meta.id` 才是实例 ID（如「绘梨衣」），`aiocqhttp` 是适配器类型名（`meta.name`）——`watch_target` 两者都能填，插件会精确匹配 `meta.id`、再按类型名选第一个实例。填错会导致在线却误判下线，见「常见问题」。

## 📝 使用指令

默认仅管理员可用（`admins_only=true`）。

| 指令（英文 / 中文） | 描述 |
| --- | --- |
| `/wd_status` / `/看门狗状态` | 查看被监控端状态、连续失败/成功数、最近探活/告警、今日掉线与离线时长、未送达条数、渠道健康度 |
| `/wd_probe [目标]` / `/看门狗探测 [目标]` | 立即对指定（默认主目标）目标跑一次真实探活并输出结果（纯诊断，不改状态/不告警） |
| `/wd_list` / `/看门狗列表` | 列出当前已加载的平台实例（ID / 适配器类型），标出当前监控项 |
| `/wd_bind <渠道>` / `/看门狗绑定 <渠道>` | 把当前会话绑定为平台渠道（`qq_official` / `webchat`）的告警目标 |
| `/wd_test [渠道]` / `/看门狗测试 [渠道]` | 向指定或全部启用渠道发测试告警 |
| `/wd_mute <分钟>` / `/看门狗静默 <分钟>` | 临时静默 N 分钟（0 取消；作用于所有监控目标） |
| `/wd_ack [目标\|all]` / `/看门狗确认 [目标\|all]` | 确认已知悉离线告警：停止持续提醒与升级；默认确认所有离线目标，恢复后自动清除 |
| `/wd_report [天数]` / `/看门狗报告 [天数]` | 近 N 天（默认 7，最大 90）可用率、平均恢复（MTTR）、平均无故障（MTBF）、最差一天 |
| `/wd_diag` / `/看门狗诊断` | 输出脱敏诊断包（实例解析、状态、渠道健康、熔断、未送达队列、最近事件） |
| `/wd_check` / `/看门狗检查` | 配置自检：目标解析、服务目标格式、渠道必填、模板占位符、升级链/静默/摘要格式、QQ 官方群会话 `scene`/`msg_id` 缓存 |
| `/wd_export` / `/看门狗导出` | 导出脱敏状态/统计/事件备份到数据目录 `exports/` 下（不含授权码/密钥/账号/地址） |
| `/wd_resend` / `/看门狗补发` | 立即补发未送达告警队列（不受退避间隔限制） |
| `/wd_history [条数]` / `/看门狗历史 [条数]` | 查看最近掉线/恢复事件（默认 10，最多 20，最新在前） |
| `/wd_stats` / `/看门狗统计` | 查看今日 / 近 7 天掉线次数、累计/最长离线、平均恢复耗时 |
| `/wd_code <值>` / `/看门狗指纹 <值>` | 把输入值按 MD5 与已存指纹比对（未存过时记录摘要），不回显原值 |
| `/wd_on` / `/看门狗开启` | 快速启用监控 |
| `/wd_off` / `/看门狗关闭` | 快速停用监控 |
| `/wd_help` / `/看门狗帮助` | 命令帮助 |

中文命令统一使用 `/看门狗*` 前缀（避免 `/状态` 这类裸短名与其他插件冲突），与英文命令等价（`@filter.command(..., alias={...})` 注册到同一处理器，管理员校验不变）。

`/wd_test` 的渠道名支持 `email` / `mail` / `webhook` / `platform` 及中文别名。

**`/wd_probe` 输出什么**：结果（在线/离线）、判定方式（平台实例 get_status / HTTP /get_status / 心跳兜底 / 无可用方式）、耗时、失败原因、当前状态机状态与连续失败/成功数、被监控端实际实例、渠道健康与配置体检。它是**纯诊断**——只调用 `probe.probe()` 读取结果，不推进状态机、不写盘、不触发告警，不会干扰后台连续失败计数，也不会误触发掉线通知。

**`/wd_code` 怎么工作**：把用户输入的值算成 32 位小写 MD5 摘要。插件启动时会把当前配置里的邮箱授权码按 MD5 生成指纹，只把**摘要**写入官方 KV（key `watchdog.secret_fingerprint`，KV 不可用时回退 `state.json`）。此后 `/wd_code <值>` 把输入的摘要与已存指纹比对，回复「匹配 / 不匹配」并只给出摘要前 8 位；若尚未记录指纹，则直接把该摘要存入。命令**绝不回显输入原值，也不把原值写入 KV、状态文件、事件日志或日志**；`/wd_status` 里的「授权码指纹」同样只显示前 8 位。MD5 在这里只作比对指纹，不参与 SMTP 认证——授权码原值仍由框架配置提供给发信链路，因此不影响邮件发送。

**`/wd_history` 与 `/wd_stats` 怎么算**：事件日志只记状态切换（掉线/恢复，最新在前）与告警结果，`/wd_history` 列出最近的切换事件（恢复事件附带本次离线时长）。进入 OFFLINE 时按本地日期记一次掉线并记下离线起点；确认恢复时累计本次离线时长、最长单次与恢复次数，`/wd_stats` 汇总今日与近 7 天的掉线次数、累计离线、最长单次与平均恢复耗时，`/wd_status` 显示今日掉线次数与未送达条数。

**未送达队列与 `/wd_resend`**：全渠道失败的告警落盘时带重试次数与上次尝试时间（`attempts` / `last_try_ts`）。探活周期按 `undelivered_retry_interval`（默认 300s）为基础做 2 倍指数退避自动重试，超过 24 小时丢弃；确认恢复时立即补发一次；`/wd_resend` 手动立即补发（不受退避间隔限制）。间隔设为 0 时关闭自动重试，但恢复补发与手动补发仍可用。

**持续离线怎么提醒**：`repeat_alert_interval` 默认 0（只发首次掉线告警）。设为正数后，持续 OFFLINE 期间每隔该时长再发一条「持续离线提醒」，正文附带已持续离线时长与连续失败次数；静默时段或 `/wd_mute` 生效时不发；恢复后自动重新计时。

## 📂 数据文件

```
data/plugin_data/astrbot_plugin_qq_watchdog/
├── state.json      # 主目标快照 + 多目标快照表（states）、最近 100 条事件、未送达队列、按目标按天统计、元数据(meta)、旧版 UMO 绑定
└── exports/        # /wd_export 生成的脱敏 JSON 备份（watchdog-export-YYYYmmdd-HHMMSS.json）
```

会话绑定等小型键值优先走**官方 KV 存储**（`Star` 继承的 `PluginKVStoreMixin`，key `watchdog.bindings`），首次启动自动迁移旧 `state.json` 中的绑定。输入值的 MD5 指纹存于同一 KV 的 `watchdog.secret_fingerprint`（回退时写 `state.json` 的 `secret_fingerprint`），**只存 32 位摘要、不存原值**。数据存储始终位于 `StarTools.get_data_dir(self.name)` 返回的插件数据目录，**不写插件自身目录**，升级/重装不会覆盖。删掉 `state.json` 等于「忘掉历史状态」，不影响监控继续运行。

## 🧪 自测

```
cd astrbot_plugin_qq_watchdog
python -m pytest tests/ -q     # 139 passed
python -m ruff check .
python -m ruff format --check .
```

单测覆盖状态机防抖/冷却/恢复/静默、分发降级/重试/去重、渠道熔断、Webhook 预设与签名、配置兼容层、平台实例 ID 解析与 `/wd_list`、多目标独立状态机/告警/统计、官方 KV 绑定与 `unique_session` 检测、输入值 MD5 指纹存放与 `/wd_code` 校验、未送达补发（退避/过期/手动/恢复优先）、掉线统计与历史事件、持续离线提醒、中文命令别名注册、静默规则增强、ACK/升级链、多目标聚合、可用率报告/诊断包、登录态与群活跃度探活、告警按钮、插件视图数据接口与操作、个人推送预设、每日定时摘要、抖动抑制、多级升级链、通用服务探活（HTTP/TCP）、群事件检测、更多推送预设（Discord/Slack/Telegram/Gotify/ntfy）、模板按事件定制与占位符校验、`/wd_check` 配置自检（含 QQ 官方群会话 `scene`/`msg_id` 缓存检查）、`/wd_export` 脱敏导出、Prometheus 指标、i18n/metadata/logo 合规。

**CI**：`.github/workflows/ci.yml` 在 push / PR 时自动跑 ruff（`--isolated --no-cache`）、mypy 类型检查（核心纯逻辑模块）、按白名单打包校验、在 AstrBot 环境下跑 pytest 并检查覆盖率门槛（`--cov-fail-under=70`）；`.github/workflows/release.yml` 在推送 `v*` tag 时自动打包 zip 并创建 GitHub Release。`main.py` 依赖 astrbot 环境，靠「在真实 AstrBot 里加载一次」验证；安装包另用框架 `_PluginUpdater.inspect_plugin_archive` / `_RepoZipUpdater._resolve_archive_root_dir` 做 zip 校验。

## ❓ 常见问题

**端在线却一直发掉线邮件？**
`watch_target` 填的是适配器类型名，但 v4.30.5 多机器人下实例 ID 才是唯一标识。插件会自动把类型名解析到该类型第一个实例；用 `/wd_probe` 看输出里的「被监控端」是不是实际实例 ID，也可以直接填 WebUI 机器人页里的实例 ID。

**`SMTPSenderRefused: 502 ...` 是什么问题？**
一般是 `email_sender` / `email_username` 填成了没有 `@` 的非法地址，或授权码不对。`MAIL FROM` 地址来自发件人/账号，按「三步配好邮件」重填。

**日志里出现「Webhook 已启用但未填地址」？**
开关开了但 `webhook_url` 空。填地址或关掉开关即可；该渠道会被自动跳过，不影响其它渠道。

**为什么告警被抑制？**
冷却期（默认 10min）、静默时段或 `/wd_mute` 生效时会记录事件但不重复发送，日志里能看到「告警被抑制」。`/wd_status` 会显示静默截止时间。

**从旧版升级后配置丢了？**
旧版把渠道塞在嵌套 `channels` 里；AstrBot 在插件实例化前会按新 schema 规范化配置并**删掉 schema 外的 `channels` 键**。因此升级前需把旧值迁移到扁平字段，全新安装无此问题，详见「📢 通知」。

**WebUI 里配置项文案不随语言切换？**
`1.2.0` 已补 `.astrbot-plugin/i18n/{zh-CN,en-US}.json`，WebUI 切到英文会显示英文配置文案。

## 📜 更新日志

当前版本：1.2.0

- 状态看板重做并修复交互：改为深色卡片式布局（概览横幅/统计卡/目标卡/事件表），并修复视图桥接 SDK 注入在页面脚本之后导致 `window.AstrBotPluginView` 为 `undefined` 的问题——页面等待 bridge 就绪后拉取 `/dashboard`，自动刷新与全部操作按钮（立即探测/确认告警/静默 1h/发送测试告警/立即探活一轮，`POST /dashboard`）可用；主题配色采用深蓝/亮蓝色系（归入本版预存，版号不变）。
- `/wd_check` 增加 QQ 官方平台会话检查：`platform_enable` + `platform_channel=qq_official` 时校验会话绑定、UMO 格式、平台实例是否存在，以及群会话 `scene="group"` / `msg_id` 缓存（私聊与已缓存群会话不误报；归入本版预存，版号不变）。
- 文档更正：复核 AstrBot v4.30.5 源码，`qq_official` / `qq_official_webhook` 已支持主动推送（私聊可直接发；群聊需先收到过群消息并受官方主动消息权限/配额限制），修正 README、配置提示与通知器注释中的旧结论（归入本版预存，版号不变）。
- 第四轮扩展：每日定时摘要（`daily_summary_enable` / `daily_summary_time`）；抖动抑制（`flap_window` / `flap_hits`）；多级升级链（`escalate_stages`）；通用服务探活（`service_targets`，HTTP/TCP）；群事件检测（`check_group_events`：被移出群/被禁言）；更多推送预设（Discord/Slack/Telegram/Gotify/ntfy）；告警模板按事件定制（`repeat_template` / `escalate_template` / `flap_template` / `aggregate_template`）与占位符校验；`/wd_check` 配置自检；`/wd_export` 脱敏备份；Prometheus `/metrics` 指标端点；WebUI 状态看板操作按钮（`POST dashboard`）；CI 增加 mypy 与覆盖率门槛（归入本版预存，版号不变）。
- 第三/第二梯队完成：ACK 确认与未确认升级链（`/wd_ack` + `escalate_after`/`escalate_channels`）、多目标同时掉线/恢复聚合（`aggregate_alerts`）、可用率报告 `/wd_report`、脱敏诊断包 `/wd_diag`、静默规则增强（多段/`quiet_weekdays`/`quiet_dates`）、账号登录态与群活跃度探活（`check_login_info`/`watch_groups`/`group_idle_timeout`）、告警按钮交互、WebUI 状态看板视图（`views/status`）、个人推送预设（Bark/PushPlus/Server酱）、命令回复按会话语言、GitHub Actions CI/Release 工作流（归入本版预存，版号不变）。
- 第二梯队扩展：`watch_targets` 多目标监控（各目标独立状态机/告警/统计，`/wd_probe [目标]`、`/wd_status` 显示各目标状态）；Webhook 预设 `webhook_type`（通用/企业微信/钉钉/飞书，填 `webhook_secret` 自动加签）；渠道熔断 `channel_breaker_threshold` / `channel_breaker_cooldown`；新增 `/wd_list` 列出平台实例（归入本版预存，版号不变）。
- 新增中文命令（统一 `/看门狗` 前缀，避免裸短名冲突）：`/看门狗状态` `/看门狗探测` `/看门狗绑定` `/看门狗测试` `/看门狗静默` `/看门狗补发` `/看门狗历史` `/看门狗统计` `/看门狗指纹` `/看门狗开启` `/看门狗关闭` `/看门狗帮助`（与 `/wd_*` 等价，`/wd_help` 同步列出；归入本版预存，版号不变）。
- 新增持续离线提醒 `repeat_alert_interval`（默认 0 关闭，按间隔重发并附已持续离线时长）；未送达告警自动退避补发（恢复优先 + `/wd_resend` 手动补发）；新增 `/wd_history`、`/wd_stats` 与 `/wd_status` 今日掉线/未送达条数；修复 `offline_threshold` / `online_threshold` / `alert_cooldown` 未接入状态机的问题（归入本版预存，版号不变）。
- 平台实例解析提示降噪：后台探活与消息心跳不再每轮重复打印「watch_target 已解析到平台实例」日志，仅在首次解析或目标实例变化时提示一次（归入本版预存，版号不变）。
- 按 AstrBot 官方开发/存储/配置/i18n/发布规范逐条对齐：持久化只用 `data/plugin_data/<plugin_name>/` 与官方 KV，网络请求全异步，配置项支持官方 i18n，插件专属 logger，`support_platforms` 使用官方适配器 ID，`version` 为不带 `v` 前缀的语义化版本。
- 补充官方 KV 绑定存储与 `unique_session` 快照检测、插件 logo、WebUI 配置文案翻译。
- 新增输入值 MD5 指纹存放与 `/wd_code` 校验命令：只存摘要、不回显也不落盘原值（归入本版，版号不变）。
- 相关整改说明与版本历史见仓库的 [Releases](https://github.com/listensu/astrbot_plugin_qq_watchdog/releases) 页面。

## ✨ Star

感谢每一位使用、反馈和提交问题的朋友。如果这个插件帮你少熬了一次夜，欢迎点一个 Star。

[![Star History](https://api.star-history.com/svg?repos=listensu/astrbot_plugin_qq_watchdog&type=Date)](https://www.star-history.com/#listensu/astrbot_plugin_qq_watchdog&Date)

## 📄 许可证

本项目基于 **AGPL-3.0** 许可证开源（见 `LICENSE`）。
