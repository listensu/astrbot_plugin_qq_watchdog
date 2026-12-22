# 🔭 看门狗 · astrbot_plugin_qq_watchdog

[![AstrBot](https://img.shields.io/badge/AstrBot-4.30.0%2B-27a7d8)](https://github.com/AstrBotDevs/AstrBot)
[![Release](https://img.shields.io/github/v/release/listensu/astrbot_plugin_watchdog?color=27a7d8&label=Release)](https://github.com/listensu/astrbot_plugin_watchdog/releases/latest)
[![License: AGPL-3.0](https://img.shields.io/badge/License-AGPL--3.0-blue.svg)](https://opensource.org/licenses/AGPL-3.0)

[**下载最新 zip / 查看 Release →**](https://github.com/listensu/astrbot_plugin_watchdog/releases/latest)

监控 AstrBot 的 QQ 机器人（OneBot v11 / `aiocqhttp`）以及 Telegram、Discord、Slack、Satori、KOOK、飞书、钉钉、Misskey 等平台实例是否在线，掉线时优先通过官方机器人（平台会话）推送告警、邮件与 Webhook 兜底，恢复时通知你。带连续失败防抖、告警冷却、静默时段与心跳兜底，避免网络抖动误报。

## ✨ 功能

- **探活**：平台实例专用探活 → HTTP `/get_status` → 消息心跳自动降级；除 OneBot（`get_status`）外，内置 Telegram / Discord / Slack / Satori / KOOK / 飞书 / 钉钉 / Misskey 八种适配器专用检测器（调各平台客户端接口确认在线并取机器人账号），其它适配器自动回落 `get_status` 或消息心跳；可选账号登录态（`check_login_info`，OneBot）与群活跃度（`watch_groups`）检查；连续失败 3 次判掉线，连续成功 2 次判恢复。
- **多目标**：`watch_targets` 可同时监控多个平台实例，各自独立状态机、告警与统计；`service_targets` 可顺带监控 HTTP / TCP 服务（`名称=http://...` 或 `名称=tcp://...`）。
- **告警渠道**：平台会话（`qq_official` / `webchat`，推荐首选）、邮件（SMTP）、Webhook，以及企业微信、钉钉、Bark、Server酱、Telegram 五个独立推送渠道；支持按序降级、并行广播、单渠道重试与连续失败熔断；全部失败时告警落盘补发（含 `/wd_resend`）。看板「通知渠道」面板显示各渠道启用 / 配置状态、熔断与最近测试结果，并支持单渠道一键测试。
- **Webhook 预设**：`generic` / `wecom` / `dingtalk` / `feishu` / `bark` / `pushplus` / `serverchan` / `discord` / `slack` / `telegram` / `gotify` / `ntfy`，群机器人填 `webhook_secret` 自动加签；支持 `webhook_template` 自定义 JSON 请求体模板与 `webhook_sign_enable` HMAC-SHA256 签名（`X-Watchdog-Timestamp` / `X-Watchdog-Signature`）。这五个常用推送渠道同时提供独立配置项（见下方「更多推送渠道」），不必再绕 Webhook 配置。
- **告警体验**：冷却与静默时段、计划维护窗口（`maintenance_windows`，窗口内暂停全部告警含紧急）、持续离线提醒（`repeat_alert_interval`）、抖动抑制（`flap_window` / `flap_hits`）、多目标聚合、ACK 确认（`/wd_ack`）与单级/多级升级链（`escalate_after` / `escalate_stages`）、每日定时摘要与每周周报（`weekly_summary_*`）、告警按钮（QQ 官方平台私聊/群消息）。
- **群事件**：`check_group_events` 检测被移出群、群解散、被禁言及恢复。
- **运维工具**：`/wd_sys` `/wd_usage` `/wd_balance` `/wd_probe` `/wd_list` `/wd_history` `/wd_stats` `/wd_report` `/wd_check` `/wd_diag` `/wd_export` 及 Prometheus `/metrics`。
- **服务器状态**：状态看板顶部以 4 列卡片（共 8 张，窄屏自动降为 2 列 / 1 列）展示主机 CPU 使用率、系统负载（1 / 5 / 15 分钟，进度条按每核负载折算）、内存、交换分区（Swap）、磁盘（数据分区）使用率与进度条，以及主进程（AstrBot 主进程）内存 / CPU / 线程 / 运行时长、网络实时收发速率与累计流量、主机运行时长；负载均值仅 Linux / macOS 提供（Windows 显示「仅 Linux / macOS 提供」）；`/metrics` 同步输出系统与进程指标（`astrbot_watchdog_system_*`、`astrbot_watchdog_process_*`、`astrbot_watchdog_net_*`）。聊天里可发 `/wd_sys`（`/看门狗系统`）随时查看主机 CPU / 内存 / 磁盘、主进程占用、网络速率与插件数据目录大小。
- **运行趋势**：状态看板新增「运行趋势」面板——CPU / 内存使用率历史折线（每轮探活采样一个点，保留最近 240 点）与近 7 天可用率柱状图。
- **模型余额**：读取 AstrBot 已配置的对话模型提供商并查询账户余额——内置 DeepSeek / 小米 MiMo / Moonshot / SiliconFlow / OpenRouter（按预设名或 API 域名自动识别）；其他厂商用 `balance_custom` 自定义 `名称=URL[|金额路径[|币种[|Token]]]`，Token 省略时自动匹配已配置提供商的密钥。看板新增「模型余额」卡片与「刷新余额」按钮，聊天可发 `/wd_balance`；`balance_alert_threshold` 可在余额不足时经现有渠道告警。
- **Token 用量与定时推送**：读取 AstrBot 的模型请求账本（`chat_usage`：`chat_request_stats` 与历史 `provider_stats`），看板新增「Token 用量」面板与「刷新用量」按钮，展示今日 / 昨日 / 近 7 天的总 tokens、调用次数、未缓存 / 缓存输入与输出，以及按模型 / 会话 / 插件的明细；聊天发 `/wd_usage [today|yesterday|7d]`（中文 `/词元用量`）。可设每日 / 每周定时推送（默认关闭），把昨日 + 近 7 天汇总与模型 Top 3 经现有告警渠道发送。
- **断网归因**：检测到掉线时探测本机外网连通性（`connectivity_check_*`），区分「被监控端/适配器异常」与「本机断网」，写入告警正文「原因判定」、模板 `{cause}`、聚合告警与看板目标标签；每个离线周期只探测一次。
- **WebUI**：扁平配置表单（渠道开关条件显示、授权码掩码、中英文案）；内置「状态看板」插件视图（深色蓝色主题），可查看目标/事件并执行探测、确认、静默等操作，另有同风格「设置」页可直接改配置、保存即生效。

> 第一次用：装好后确认 `watch_target`（默认 `aiocqhttp` 即可，多实例建议用 `/wd_probe` 核对实例 ID），在 WebUI 打开一个告警渠道填好参数，用 `/wd_test email` 等验证送达，再 `/wd_status` 看状态即可。其余阈值都有默认值。

## 📦 安装

1. 将 `astrbot_plugin_qq_watchdog.zip` 上传到 AstrBot WebUI → 插件管理；或把整个目录放入 `data/plugins/`（目录名必须为 `astrbot_plugin_qq_watchdog`）。
2. 重启 AstrBot 或重载插件。
3. 依赖：`httpx`（随 AstrBot 主环境已有）；邮件渠道使用标准库 `smtplib`，无需额外安装第三方依赖。

## 🛠️ 快速配置

WebUI → 插件管理 → 看门狗 → 插件配置，常用项如下（完整项与说明见配置表单，所有项均有默认值）。也可在状态看板顶部切到「设置」页修改，保存后立即生效，无需重载插件。

| 配置 | 默认 | 说明 |
| --- | --- | --- |
| `watch_target` | `aiocqhttp` | 适配器类型名或平台实例 ID；支持 OneBot 与 telegram / discord / slack / satori / kook / lark / dingtalk / misskey（其它适配器走消息心跳）；填错会误判离线，用 `/wd_probe` 核对 |
| `watch_targets` | `[]` | 多目标列表，非空时覆盖 `watch_target`；各目标独立状态机、告警与统计 |
| `probe_interval` / `probe_timeout` | 10 / 3 | 探活周期与单次超时（秒） |
| `offline_threshold` / `online_threshold` | 3 / 2 | 判掉线 / 判恢复的连续次数 |
| `alert_cooldown` / `heartbeat_timeout` | 600 / 120 | 告警冷却、心跳超时（秒） |
| `http_status_url` / `http_token` | 空 | 协议端 HTTP `/get_status` 地址与访问 Token（可选；Token 鉴权需 v1.4.5+）。看板「设置」页可点「自动检测」扫描本机 3000/3001/5700/6700 端口；容器部署见下方「容器 / Docker 部署教程」 |
| `email_enable` 等 | 关 | 兜底渠道：填 SMTP 服务器（QQ 邮箱 `smtp.qq.com`）、端口（465/SSL 或 587/STARTTLS）、账号、**授权码**（非登录密码）、收件人；授权码获取见下文 |
| `webhook_enable` / `webhook_url` / `webhook_secret` / `webhook_type` | 关 / 空 | Webhook 开关、地址、签名密钥与预设类型 |
| `webhook_template` / `webhook_sign_enable` | 空 / 关 | 自定义 JSON 模板（`$title` `$text` `$content` `$timestamp`）与 HMAC 签名头 |
| `wecom_enable` / `wecom_url` | 关 / 空 | 企业微信群机器人 Webhook 地址（含 `key`） |
| `dingtalk_enable` / `dingtalk_url` / `dingtalk_secret` | 关 / 空 / 空 | 钉钉自定义机器人 Webhook 与加签密钥（安全设置选加签时填写） |
| `bark_enable` / `bark_server` / `bark_key` | 关 / `https://api.day.app` / 空 | Bark iOS 推送：服务器地址与 App 首页的设备 Key |
| `serverchan_enable` / `serverchan_sendkey` | 关 / 空 | Server酱 SendKey（`SCT...` Turbo 或 `sctp...` Server酱³，自动匹配接口） |
| `telegram_enable` / `telegram_bot_token` / `telegram_chat_id` / `telegram_api_base` | 关 / 空 / 空 / `https://api.telegram.org` | Telegram Bot Token、接收 Chat ID 与可选反向代理地址 |
| `platform_enable` / `platform_channel` / `platform_umo` | 关 / `webchat` / 空 | 平台会话告警（推荐首选）；也可用 `/wd_bind <渠道>` 绑定当前会话 |
| `repeat_alert_interval` / `flap_window` / `flap_hits` | 1800 / 300 / 3 | 持续离线每 30 分钟提醒一次；5 分钟窗口内掉线 3 次判抖动只发一条 |
| `quiet_hours` / `quiet_weekdays` / `quiet_dates` | `23:00-07:00` / 空 / 空 | 静默时段及生效星期/日期；默认夜间静默，紧急告警仍送达（`quiet_urgent_exception`） |
| `maintenance_windows` | 空 | 计划维护窗口（如 `2026-12-25 02:00-03:00`，逗号/换行分隔）；窗口内暂停所有告警但仍探活与统计 |
| `weekly_summary_enable` / `weekly_summary_weekday` / `weekly_summary_time` | 关 / `mon` / `09:00` | 每周定时周报（近 7 天与近 30 天可用率/掉线次数/离线时长） |
| `connectivity_check_enable` / `connectivity_check_urls` / `connectivity_timeout` | 开 / 内置两地址 / 3 | 掉线归因：探测本机外网连通性并写入告警「原因判定」与看板 |
| `balance_enable` / `balance_refresh_interval` | 开 / 300 | 模型余额查询开关与后台刷新周期（秒，最小 30） |
| `balance_alert_threshold` | 0 | 任一模型账户余额不高于该值时经现有渠道告警一次（0=关闭，冷却同 `alert_cooldown`） |
| `balance_custom` | `[]` | 自定义厂商余额接口，每项 `名称=URL[|金额路径[|币种[|Token]]]`，见下方「模型余额查询」 |
| `usage_enable` | 开 | Token 用量统计开关（读取 AstrBot 模型请求账本，不调用外部接口） |
| `usage_daily_enable` / `usage_daily_time` | 关 / `09:00` | 每日 Token 用量推送开关与发送时间（本地时间 HH:MM） |
| `usage_weekly_enable` / `usage_weekly_weekday` / `usage_weekly_time` | 关 / `mon` / `09:00` | 每周 Token 用量推送开关、星期与发送时间 |
| `escalate_after` / `escalate_channels` | 0 / `platform,email` | 未确认升级时长（0=关闭）与升级渠道（默认随主渠道：平台优先、邮件兜底） |
| `admins_only` | `true` | 指令仅管理员可用，建议保持开启 |

**平台会话与 QQ 官方机器人（推荐首选）**：告警优先走官方机器人推送——被监控的 NapCat/适配器掉线后，官方机器人的连接独立于它，告警仍能送达。AstrBot v4.30.5 的 `qq_official` / `qq_official_webhook` 已支持主动推送——私聊可直接发送；群聊需机器人先在该群收到过消息（缓存 `scene="group"` / `msg_id`）且受官方主动消息权限/配额限制。`context.send_message()` 返回值无法完全感知适配器跳过，请用 `/wd_test platform` 实测并搭配邮件或 Webhook 兜底。`/wd_check` 会校验绑定、UMO 格式、实例与群会话缓存。

### 📮 如何获取 QQ 邮箱 SMTP 授权码

邮件兜底推荐 QQ 邮箱。密码栏要填的是**授权码**（16 位），不是 QQ 登录密码，获取步骤：

1. 浏览器登录 [QQ 邮箱](https://mail.qq.com) 网页版。
2. 顶部 **设置 → 账号**，找到「POP3/IMAP/SMTP/Exchange/CardDAV/CalDAV 服务」。
3. 开启 **IMAP/SMTP 服务**（按提示发一条短信验证密保手机）。
4. 验证成功后点 **生成授权码**（或「生成新授权码」），复制弹出的 16 位字符；**只显示这一次**，请先存好。旧授权码会在重新生成后失效。
5. 回到 AstrBot → 插件管理 → 看门狗 → 插件配置，按下面填好并保存：

| 配置项 | QQ 邮箱示例 |
| --- | --- |
| `email_enable` | 开 |
| `email_smtp_host` | `smtp.qq.com` |
| `email_smtp_port` / `email_use_ssl` | `465` / 开（SSL）；若用 587 则关 SSL 走 STARTTLS |
| `email_username` | 你的完整邮箱，如 `123456789@qq.com` |
| `email_password` | 上一步复制的 **16 位授权码**（不是 QQ 密码） |
| `email_sender` | 可留空（默认同账号） |
| `email_recipients` | 收件人邮箱，多个用逗号分隔 |

6. 发一条测试：`/wd_test email`。收到即配置成功；收不到先看「常见问题」里的 `SMTPSenderRefused`，再核对端口/SSL 与授权码是否过期。

> 其他邮箱（163、Gmail 等）同理：在邮箱设置里开启 SMTP，获取**授权码/应用专用密码**后填入即可。授权码会由框架写入本地配置文件，请勿截图外传或提交到公开仓库。

### 📲 更多推送渠道（企业微信 / 钉钉 / Bark / Server酱 / Telegram）

在设置页「更多推送渠道」分组按需开启；这些渠道与邮件、Webhook、平台会话并列，可同时启用，也可加入 `channel_order` 参与降级、加入 `escalate_channels` 参与升级通知。每个渠道都可用 `/wd_test <渠道>` 或看板「通知渠道」面板的「测试」按钮单独验证。

| 渠道 | 需要填写 | 获取方式 / 说明 |
| --- | --- | --- |
| 企业微信 | `wecom_url` | 企业微信群 → 添加群机器人 → 复制 Webhook 地址（含 `key`） |
| 钉钉 | `dingtalk_url`，可选 `dingtalk_secret` | 钉钉群 → 添加自定义机器人 → 复制 Webhook；安全设置选「加签」时把 `SEC...` 密钥填到 `dingtalk_secret`，发送时自动追加 `timestamp` + `sign` |
| Bark | `bark_key`，可选 `bark_server` | iPhone 安装 Bark App，复制首页的设备 Key；自建服务或代理可修改 `bark_server`，推送走 `<server>/push` |
| Server酱 | `serverchan_sendkey` | [Server酱](https://sct.ftqq.com/) 后台复制 SendKey；`SCT...` 走 Turbo 接口，`sctp<uid>t...` 自动走 Server酱³ 接口 |
| Telegram | `telegram_bot_token`、`telegram_chat_id`，可选 `telegram_api_base` | 向 [@BotFather](https://t.me/BotFather) 创建机器人获取 Token；向 @userinfobot 发消息查询 Chat ID；国内服务器可把 `telegram_api_base` 改为反向代理地址 |

示例：`/wd_test wecom`、`/wd_test 钉钉`、`/wd_test bark`、`/wd_test serverchan`、`/wd_test telegram`。配置不完整时 `/wd_check` 与看板渠道面板会给出具体缺少的字段。

### 🔌 如何设置协议端 HTTP 服务（可选，推荐）

`http_status_url` 是第二种探活方式（HTTP `GET /get_status`），也是账号登录态复核（`check_login_info`）、群事件检测（`check_group_events`）与看板「自动检测」的基础。留空也能靠「平台适配器接口 + 消息心跳」监控；填了之后可以直接向协议端确认 QQ 是否在线，判定更准确。

**以 NapCat（OneBot v11）为例：**

1. 打开 NapCat WebUI（默认 `http://127.0.0.1:6099`），进入 **网络配置**。
2. 在 **HTTP 服务器** 下点 **新建**，按下表填写：

| 配置项 | 建议值 | 说明 |
| --- | --- | --- |
| 名称 | `watchdog-http` | 任意，仅作标识 |
| 启用 | 开 | 不启用则端口不监听 |
| Host | `127.0.0.1` | 协议端与 AstrBot 同机 / 同一网络命名空间时用 `127.0.0.1`；跨容器、跨机部署必须填 `0.0.0.0` 并用防火墙限制来源 |
| 端口 | `3000` | 看板「自动检测」默认扫描 `3000 / 3001 / 5700 / 6700`；用其他端口也可以手动填 |
| 消息格式 | `array`（或 `string`） | 不影响 `/get_status` 与 `get_login_info` |
| Token | 本机可**留空**；跨容器/远程**必须填写** | 看门狗会以 `Authorization: Bearer <http_token>` 携带。NapCat 未配置 Token 时会强制把 Host 限制为 `127.0.0.1`，跨容器无法访问；填写随机 Token 并同步到看板 `http_token` 即可 |

3. 保存（NapCat 一般热生效，无需重启），访问协议端地址（如 `http://127.0.0.1:3000/get_status`），应返回类似 `{"status":"ok","retcode":0,"data":{"online":true,"good":true}}` 的 JSON；返回 404 说明服务未开启或端口不对，返回 401 / 403 说明 Token 未填写或不匹配。
4. 回到 AstrBot 看板「设置 → 监控与探活」，在 `http_status_url` 旁点 **自动检测**——扫描本机 `3000 / 3001 / 5700 / 6700` 端口，识别到 OneBot 风格 JSON 后自动填入首个可用地址（如 `http://127.0.0.1:3000/get_status`），并列出全部候选（在线 / 离线、延迟，点击可切换）；也可以直接手动填写该地址。协议端设置了 Token 时，在下方 `http_token` 填入同一个字符串，保存即生效。
5. 验证：`/wd_probe` 查看探活方式与原因，`/wd_check` 复核配置。

> **更严格复核登录态（可选）**：开启 `check_login_info` 后，基础探活成功还会调用同地址的 `get_login_info`，拿不到 `user_id` 即判异常，可识别「HTTP 接口在线但 QQ 已被挤下线」；该检查依赖 `http_status_url`。

> **容器 / Docker 部署**：AstrBot 在容器里时 `127.0.0.1` 指向容器自身，访问不到另一个容器或宿主机上的协议端。请按下方「容器 / Docker 部署教程」改用协议端容器名，并在协议端设置 Host `0.0.0.0` 与 Token。

> 其他 OneBot v11 协议端（Lagrange.OneBot、LLOneBot、go-cqhttp 等）同理：开启 HTTP 服务、记下端口，按 `http://<host>:<port>/get_status` 填写，需要鉴权时把 Token 填到 `http_token` 即可。

### 🐳 容器 / Docker 部署教程

适用：AstrBot 和协议端（如 NapCat）分别跑在不同容器里的部署（docker compose、宝塔 Docker、Portainer 等）。如果两者在同一个容器或共享 `network_mode`，直接填 `http://127.0.0.1:3000/get_status`，Token 可留空。

**原理**：容器里的 `127.0.0.1` 是容器自己的回环地址；要访问另一个容器，得走 Docker 网络并使用**容器名**（同一自定义网络中，Docker 内置 DNS 可直接解析容器名）。同时协议端 HTTP 服务必须监听 `0.0.0.0`（只监听 `127.0.0.1` 时其他容器连不进来），并设置 Token；看门狗在配置了 `http_token` 时会带上 `Authorization: Bearer <token>` 访问（**Token 鉴权需 v1.4.5 及以上**）。

下面以容器名 `astrbot`（AstrBot）与 `napcat`（NapCat）为例，替换成你自己的即可。

**第 1 步：确认两个容器在同一网络**

```bash
docker ps --format 'table {{.Names}}\t{{.Image}}\t{{.Networks}}'
```

`Networks` 列有交集（例如都在 `bot-net`）即可。没有交集时二选一：

- 在 compose 里把两个服务声明到同一个 `networks`（推荐，重建后仍生效）；
- 临时接入：`docker network connect <网络名> <容器名>`，对两个容器各执行一次（容器重建后需重新执行）。

**第 2 步：让 NapCat 的 HTTP 服务监听 `0.0.0.0` 并设置 Token**

打开 NapCat WebUI（默认 `http://<服务器IP>:6099`）→ **网络配置** → **HTTP 服务器** → 新建（或编辑已有的 `watchdog-http`）：

| 配置项 | 填写 | 说明 |
| --- | --- | --- |
| 名称 | `watchdog-http` | 任意，仅作标识 |
| 启用 | 开 | 否则不监听 |
| Host | `0.0.0.0` | **必须是 `0.0.0.0`**；`127.0.0.1` 只允许容器自己访问 |
| 端口 | `3000` | 这里指容器内端口，与是否映射到宿主机无关 |
| 消息格式 | `array`（或 `string`） | 不影响 `/get_status` |
| Token | **随机字符串，必填** | 例如 `openssl rand -hex 16` 生成 32 位；NapCat 在 Token 为空时会强制把 Host 改回 `127.0.0.1` |

保存即可（一般热生效，无需重启 NapCat 容器）。**安全提示**：不要把 3000 端口映射到公网，不要给这个 HTTP 服务留空 Token；只有跨机部署才需要映射端口，且用防火墙限制来源 IP。

**第 3 步：在 AstrBot 看板填地址与 Token**

AstrBot WebUI → 插件管理 → 看门狗 → **状态看板** → **设置** → **监控与探活**：

- `http_status_url`：`http://napcat:3000/get_status`（`napcat` 换成协议端容器名；用**容器内端口**，不是宿主机映射端口）
- `http_token`：第 2 步设置的同一个 Token（不用带 `Bearer ` 前缀）
- 点保存，立即生效（插件会按新配置重建探活器，无需重启容器）

> 容器里不必用「自动检测」：它只扫描 AstrBot 容器自身的 `127.0.0.1`，扫不到别的容器，请直接手填。

**第 4 步：验证**

在 AstrBot 容器内用插件已保存的配置请求一次（不会把 Token 显示到终端）：

```bash
docker exec -i <AstrBot容器名> python - <<'PY'
import json, urllib.request
p = "/AstrBot/data/config/astrbot_plugin_qq_watchdog_config.json"
cfg = json.load(open(p, encoding="utf-8-sig"))
tok = (cfg.get("http_token") or "").strip()
req = urllib.request.Request(cfg["http_status_url"], headers={"Authorization": f"Bearer {tok}"} if tok else {})
with urllib.request.urlopen(req, timeout=5) as r:
    print(r.status, r.read().decode()[:300])
PY
```

看到 `200 {"status":"ok","retcode":0,"data":{"online":true,"good":true},...}` 即通。还可打开 `check_login_info`，用 `get_login_info` 进一步复核登录态；随后执行 `/wd_probe`、`/wd_check` 复核配置，看板顶部目标应显示在线。

> 容器内数据目录若不是 `/AstrBot/data`，把脚本里的路径换成实际挂载路径。配置文件为 UTF-8（可能带 BOM），用 `utf-8-sig` 读取最稳妥。

**常见问题**

| 现象 | 原因与处理 |
| --- | --- |
| `Connection refused` / 连接被拒 | 协议端 Host 仍是 `127.0.0.1`（改成 `0.0.0.0`）；或两个容器不在同一网络；或容器名 / 端口写错（用第 1 步输出核对） |
| `403` / `401` | Token 不一致或未填 `http_token`；确认 NapCat 与看板里是同一个 Token，且 `http_token` 非空 |
| `404` | 路径或端口不对，应为 `http://<容器名>:<端口>/get_status` |
| 看板「自动检测」没有结果 | 容器内只能扫到本机回环，属正常；手动填写容器名地址 |
| 改了 NapCat 配置没生效 | 确认已点保存；仍不行再 `docker restart <协议端容器名>`（QQ 会短暂断线重连） |

**不同部署形态速查**

| 部署形态 | `http_status_url` | 协议端 Host / Token |
| --- | --- | --- |
| 同一容器，或 `network_mode: service:<协议端>` | `http://127.0.0.1:3000/get_status` | `127.0.0.1` 或 `0.0.0.0` / 可留空（建议设置） |
| 两个容器在同一 Docker 网络（推荐） | `http://<协议端容器名或服务名>:3000/get_status` | `0.0.0.0` / **必填** |
| 协议端在宿主机，AstrBot 在容器 | `http://host.docker.internal:3000/get_status`（Linux 需为容器加 `extra_hosts: ["host.docker.internal:host-gateway"]`，或填 docker0 网关如 `172.17.0.1`） | `0.0.0.0` / **必填** |
| 协议端在另一台机器 | `http://<服务器IP或域名>:3000/get_status` | `0.0.0.0` / **必填**，并限防火墙来源 |

### 💰 模型余额查询

AstrBot 本身不提供余额查询；插件读取 `context.get_all_providers()` 中已加载的对话模型提供商（预设名 `provider`、`api_base`、`key`），由插件后端直接向厂商余额接口查询。密钥只用于本次请求，不会出现在看板、命令回复、日志与导出数据中。

**内置适配器**（按预设名 / 类型 / API 域名自动识别）：

| 厂商 | 余额接口 | 展示字段 |
| --- | --- | --- |
| DeepSeek | `GET /user/balance`（`api_base` 根域名） | 总余额、充值余额、赠金 |
| 小米 MiMo | `GET /v1/platform/balance` | 总可用、现金、赠金、冻结、可用授信 |
| Moonshot | `GET /v1/users/me/balance` | 可用余额、现金、代金券 |
| SiliconFlow | `GET /v1/user/info` | 总余额、充值余额 |
| OpenRouter | `GET /api/v1/credits` | 总额 − 已用（USD） |

**其他厂商**：在 `balance_custom` 中每项填一条 `名称=URL[|金额路径[|币种[|Token]]]`：

- 金额路径是 JSON 点路径，支持 `a.b[0].c`；留空时自动识别 `total_available` / `balance` / `totalBalance` 等常见字段；
- 币种默认 `CNY`（支持 `USD` / `EUR` 等，决定金额符号）；
- Token 可省略：按名称（等于 provider id / 预设名 / 模型名）或 URL 域名自动匹配 AstrBot 已配置提供商的密钥，也可在末尾直接写 Token；
- 名称命中已配置提供商时，自定义接口会覆盖内置适配器；
- 示例：`MyVendor=https://api.example.com/balance|data.balance|CNY`、`MyVendor=https://api.example.com/balance|data.balance|USD|sk-xxx`

**查看与告警**：看板「模型余额」面板展示各提供商余额与明细，点「刷新余额」立即查询；聊天发 `/wd_balance`（`/看门狗余额`）；`/wd_check` 会校验 `balance_custom` 格式。`balance_alert_threshold` 大于 0 时，任一账户余额不高于阈值即经现有告警渠道提醒（受静默时段、维护窗口与 `alert_cooldown` 约束）。每次刷新会在日志记录一行汇总（只含金额与错误）。

> 余额是厂商账户 / API Key 的**金额**，不是 token 数量；各厂商返回币种可能不同。查询失败（401/403、超时等）会在卡片与命令中显示原因，不影响 QQ 监控。容器 / 远程部署时由 AstrBot 容器发起请求，需保证容器可访问对应厂商域名。

### 📊 Token 用量与定时推送

数据直接读取 AstrBot 的请求级用量账本（`chat_usage` 视图：新账本 `chat_request_stats` + 历史 `provider_stats`），不额外调用模型、不需要配置密钥。统计口径与 AstrBot 自带统计页一致：

- 总 tokens = 未缓存输入 + 缓存输入 + 输出，同时展示缓存命中率与调用成功次数；
- **今日**：本地今天 00:00 至今；**昨日**：昨天全天；**近 7 天**：今天之前 7 个完整自然日（不含今天）；
- 看板按模型（`provider/model`）、会话来源（umo）、插件分组展示明细，会话与插件各取 Top 5；聊天命令与定时推送只保留**按模型 Top 3**，保持消息精简。

**看板**：状态看板新增「Token 用量」面板——今日 / 昨日 / 近 7 天三张汇总卡 + 按模型 / 会话 / 插件明细，点「刷新用量」立即重算；结果缓存 60 秒，看板轮询会自动更新。

**聊天命令**：`/wd_usage`（中文 `/词元用量`）默认看近 7 天，可带范围参数：

| 命令 | 说明 |
| --- | --- |
| `/wd_usage today` · `/词元用量 today` | 今日用量明细 |
| `/wd_usage yesterday` · `/词元用量 yesterday` | 昨日用量明细 |
| `/wd_usage 7d`（默认）· `/词元用量 7d` | 前 7 个完整自然日的用量明细 |

**定时推送**（默认关闭，走现有告警渠道——平台会话 / 邮件 / Webhook / 企业微信 / 钉钉 / Bark / Server酱 / Telegram，由渠道配置决定）：

- `usage_daily_enable` + `usage_daily_time`（默认 `09:00`）：每天到点后发一次「用量日报」，包含昨日汇总、近 7 天汇总与日均、按模型 Top 3；
- `usage_weekly_enable` + `usage_weekly_weekday`（默认 `mon`）+ `usage_weekly_time`（默认 `09:00`）：每周指定星期到点后发一次「用量周报」，内容结构相同；
- 与每日摘要 / 周报一样，到点后的首轮探活周期发送一次并按日期去重；推送与命令只包含 token 数量与分组名称，不包含密钥，也不估算费用；
- `/wd_check` 会校验两个推送时间格式；`/wd_export` 的配置摘要包含这些开关与时间。

> 会话来源直接显示 AstrBot 的 umo（过长截断）。仅 AstrBot v4.30+ 提供该账本与 `chat_usage` 视图；旧版本会在面板与命令中提示未提供数据库接口，不影响 QQ 监控与其余功能。

## 📝 指令

默认仅管理员可用（`admins_only=true`），英文与中文命令等价：

| 指令 | 说明 |
| --- | --- |
| `/wd_status` · `/看门狗状态` | 查看目标状态、连续失败/成功、最近探活、今日掉线与未送达、渠道健康 |
| `/wd_sys` · `/看门狗系统` | 查看服务器状态：主机 CPU / 内存 / 磁盘、主进程 CPU / 内存 / 线程、网络速率、插件数据目录占用 |
| `/wd_balance` · `/看门狗余额` | 查询 AstrBot 已配置模型提供商的账户余额（立即刷新） |
| `/wd_usage [范围]` · `/词元用量 [范围]` | 查看 Token 用量明细（`today` / `yesterday` / `7d`，默认 `7d`） |
| `/wd_probe [目标]` · `/看门狗探测` | 对目标跑一次真实探活并输出结果（纯诊断，不改状态不告警） |
| `/wd_list` · `/看门狗列表` | 列出已加载的平台实例并标出当前监控项 |
| `/wd_bind <渠道>` · `/看门狗绑定` | 绑定当前会话为平台渠道目标（`qq_official` / `webchat`） |
| `/wd_test [渠道]` · `/看门狗测试` | 向指定或全部启用渠道发测试告警 |
| `/wd_mute <分钟>` · `/看门狗静默` | 临时静默 N 分钟（0 取消） |
| `/wd_ack [目标\|all]` · `/看门狗确认` | 确认离线告警，停止持续提醒与升级 |
| `/wd_resend` · `/看门狗补发` | 立即补发未送达告警 |
| `/wd_history [条数]` · `/看门狗历史` | 最近掉线/恢复事件（默认 10，最多 20） |
| `/wd_stats` · `/看门狗统计` | 今日/近 7 天掉线次数、离线时长、平均恢复耗时 |
| `/wd_report [天数]` · `/看门狗报告` | 可用率、MTTR、MTBF、最差一天（默认 7 天，最多 90） |
| `/wd_check` · `/看门狗检查` | 配置自检（目标解析、渠道必填、模板占位符、时间格式、QQ 官方会话缓存） |
| `/wd_diag` · `/看门狗诊断` | 输出脱敏诊断包 |
| `/wd_export` · `/看门狗导出` | 导出脱敏状态/统计/事件到 `exports/` |
| `/wd_code <值>` · `/看门狗指纹` | 以 MD5 比对已存授权码指纹（只显示摘要前 8 位，不回显原值） |
| `/wd_on` / `/wd_off` · `/看门狗开启` / `/看门狗关闭` | 启用 / 停用后台监控 |
| `/wd_help` · `/看门狗帮助` | 命令帮助 |

## 💾 数据与安全

- 数据目录：`data/plugin_data/astrbot_plugin_qq_watchdog/`（`state.json` 存状态快照、最近事件、未送达队列与按天统计；`exports/` 存导出备份）。会话绑定优先存官方 KV（`watchdog.bindings`）。
- 告警模板支持占位符（设置页各模板提示中同样写明含义）：`{event}`=事件类型（掉线/恢复/持续离线/升级/抖动/测试）、`{target}`=被监控端名称、`{time}`=告警时间、`{reason}`=最后错误原因、`{failures}`=连续失败次数、`{action}`=建议操作、`{duration}`=本轮离线时长、`{cause}`=断网归因（适配器异常/本机断网/未判定）、`{flap_count}`=窗口内抖动次数、`{flap_window}`=抖动统计窗口时长、`{level}`=升级级别；汇总模板：`{time}`=汇总时间、`{lines}`=各目标明细行、`{n}`=目标数、`{event}`=事件代码（offline / recover）；Webhook JSON 模板：`$title`=告警标题、`$text`=告警正文、`$content`=标题+正文文本、`$timestamp`=Unix 秒时间戳（整数）。
- **授权码安全**：邮箱授权码在 WebUI 掩码显示，但会由框架明文写入 `data/config/astrbot_plugin_qq_watchdog_config.json`，提交仓库或截图前请检查；插件自身只保存 MD5 指纹。
- 建议不要关闭 `admins_only`；渠道优先级推荐「平台会话（官方机器人）优先、邮件兜底」，不要只配单一渠道；告警收件人先填自己邮箱测试。

## ⚠️ 兼容与升级

- 需要 **AstrBot 4.30.0+**（已在 4.30.5 验证）、Python 3.10+；网络请求全部异步（`httpx`；SMTP 使用标准库 `smtplib` 经 `asyncio.to_thread` 发送，不阻塞事件循环）。
- v4.30.5 多机器人环境里 `meta.id` 是实例 ID，`aiocqhttp` 是适配器类型名；`watch_target` 两者都可填，插件会优先精确匹配实例 ID。
- 多平台探活按实例 `meta().name` 分派：`aiocqhttp`（OneBot）走 `get_status`；`telegram` / `discord` / `slack` / `satori` / `kook` / `lark` / `dingtalk` / `misskey` 走各自客户端接口（`get_me`、`is_ready()`、`auth_test`、READY 帧、`get_bot_info`、飞书 bot info、`get_access_token`、`get_current_user`）；其他适配器保持原有 `get_status` / 心跳兜底。
- **从旧版（v1.0 之前）升级**：旧版嵌套 `channels` 配置会被新 schema 删除，请先在 WebUI 按扁平字段重填渠道参数；数据目录 `state.json` 无需迁移。自 1.2.0 起持久化始终写入插件数据目录，不写插件自身目录。

## ❓ 常见问题

- **在线却一直报掉线？** `watch_target` 可能填了类型名但实际应填实例 ID；用 `/wd_probe` 查看解析结果后改成正确实例 ID。
- **邮件报 `SMTPSenderRefused: 502`？** 检查发件人/账号是否为完整邮箱地址、授权码是否正确（不是登录密码），以及 SSL/端口是否匹配（465 开 SSL，587 走 STARTTLS）。
- **告警没收到？** 检查是否处于冷却期、静默时段或被 `/wd_mute`，以及渠道配置是否完整（`/wd_check` 和 `/wd_test` 可定位）；未送达告警会在恢复时或 `/wd_resend` 补发。
- **修改配置后不生效？** 在 WebUI 配置表单保存后重载插件；若用状态看板「设置」页保存，插件会自动重建渠道、目标与探活器，立即生效。WebUI 配置文案已支持中英文切换。
- **保存设置提示「包含不支持的选项」？** 旧版页面或旧配置可能把 `platform_channel` 的值（`qq_official` / `webchat`）误存进渠道优先级；请强制刷新页面（Ctrl+F5）后重新勾选保存，插件会自动忽略不支持的选项。

## 🧪 开发与自测

```
cd astrbot_plugin_qq_watchdog
python -m pytest tests/ -q          # 275 passed
python -m ruff check --isolated --no-cache .
python -m ruff format --isolated --no-cache --check .
```

CI 见 `.github/workflows/ci.yml`：ruff、核心模块 mypy、白名单打包校验、AstrBot 环境 pytest + 覆盖率门槛（70%）；推送 `v*` tag 时 `release.yml` 自动打包并创建 Release。插件结构：`main.py`（指令/生命周期）、`utils.py` 与 `config_mixin.py`/`watch_mixin.py`/`alert_mixin.py`/`web_mixin.py`（配置/巡检/告警/看板）、`probe.py`（探活）、`platform_health.py`（多平台适配器专用探活）、`state_machine.py`、`dispatcher.py`、`store.py`、`group_watch.py`、`i18n.py`、`notifiers/`、`sysinfo.py`（服务器状态采集）、`balance.py`/`balance_mixin.py`（模型余额）、`usage.py`/`usage_mixin.py`（Token 用量）、`views/status/index.html`、`scripts/build_zip.py`、`tests/`。

## 📜 更新日志

当前版本：`1.4.5`（2026-12-22，详见 [Releases](https://github.com/listensu/astrbot_plugin_watchdog/releases) 与 [CHANGELOG.md](CHANGELOG.md)）

> 本表**只保留当前版本**；完整历史见 [CHANGELOG.md](CHANGELOG.md)。纯文档更新不记入本表。

### 新增

- **更多通知渠道**：除邮件 / Webhook / 平台会话外，新增企业微信、钉钉、Bark、Server酱、Telegram 五个独立渠道（`wecom_*` / `dingtalk_*` / `bark_*` / `serverchan_*` / `telegram_*`），支持加入 `channel_order` 降级与 `escalate_channels` 升级、`/wd_test <渠道>` 单测与中文别名；钉钉自动加签、Server酱自动区分 Turbo / Server酱³ 接口。
- **看板增强**：新增「通知渠道」面板，展示每个渠道的启用 / 配置状态、配置缺失提示、熔断状态与最近一次测试结果，并支持单渠道一键测试发送；设置页把渠道拆分为「告警渠道」与「更多推送渠道」两个分组。
- **Token 用量与定时推送**：新增 `usage_enable` / `usage_daily_enable` / `usage_daily_time` / `usage_weekly_enable` / `usage_weekly_weekday` / `usage_weekly_time` 配置与 `/wd_usage [today|yesterday|7d]`（中文 `/词元用量`）命令。读取 AstrBot 请求级用量账本（`chat_usage`：`chat_request_stats` + 历史 `provider_stats`），看板新增「Token 用量」面板（今日 / 昨日 / 近 7 天汇总 + 按模型 / 会话 / 插件明细 + 刷新按钮）；支持每日 / 每周定时推送（昨日 + 近 7 天汇总 + 模型 Top 3，经现有告警渠道发送；聊天与推送只列模型 Top 3，完整会话 / 插件明细仅看板展示）。
- **模型余额查询**：新增 `balance_enable` / `balance_refresh_interval` / `balance_alert_threshold` / `balance_custom` 配置与 `/wd_balance`（`/看门狗余额`）命令。读取 AstrBot 已配置的对话模型提供商，内置 DeepSeek / 小米 MiMo / Moonshot / SiliconFlow / OpenRouter 余额适配器（按预设名或 API 域名自动识别），其他厂商可在 `balance_custom` 用 `名称=URL[|金额路径[|币种[|Token]]]` 自定义，Token 省略时自动匹配已配置提供商的密钥。看板新增「模型余额」卡片与「刷新余额」按钮；余额不高于阈值时经现有渠道告警。
- **OneBot HTTP Token 鉴权**：新增配置项 `http_token`。协议端 HTTP 服务器启用 Token 后，探活 `/get_status`、`get_login_info` 登录态复核、`get_group_list` / `get_group_member_info` 群事件检测以及看板「自动检测」都会自动携带 `Authorization: Bearer <token>`（兼容直接粘贴带 `Bearer` 前缀的 Token）。Token 错误收到 403 时，错误原因会直接提示核对 `http_token`。

### 改进

- **多平台适配器探活**：新增 `platform_health.py`，为 Telegram（`get_me`）、Discord（`is_ready()` / `application_info`）、Slack（`auth_test`）、Satori（running / READY 帧 / websocket / logins）、KOOK（`get_bot_info`）、飞书（开放平台 bot info）、钉钉（websocket 状态 + `get_access_token`）、Misskey（`get_current_user`）提供专用检测器，按平台实例 `meta().name` 自动分派并取机器人账号；非 OneBot 平台不再误用 OneBot 的 HTTP `/get_status`，探活支持多目标消息心跳按平台实例分别记录。
- **容器 / Docker 部署教程**：新增独立的「容器 / Docker 部署教程」小节——确认两个容器在同一 Docker 网络、NapCat HTTP 服务设 `0.0.0.0` + Token、看板填 `http://<容器名>:3000/get_status` 与 `http_token`、在 AstrBot 容器内运行验证命令，并附常见报错排错表与不同部署形态速查。
- **设置页**：监控与探活分组新增 `http_token`，保存后立即重建探活器与群事件巡检器；新增「模型余额」分组（开关、刷新周期、告警阈值、自定义余额接口）与「Token 用量」分组（统计开关、每日 / 每周推送开关与时间）。`/wd_check` 会校验 `balance_custom` 格式与用量推送时间格式。
- **模板占位符说明**：设置页各告警模板与 Webhook 模板的提示逐项写明占位符含义（如 `{event}`=事件类型、`{target}`=被监控端名称、`{cause}`=断网归因、`$title`=告警标题、`$timestamp`=Unix 秒时间戳），中英文提示同步。
- **服务器状态卡片**：看板「服务器状态」从 6 张扩为 8 张（新增「系统负载」「交换分区」独立卡片，负载均值与 Swap 不再挤在 CPU / 内存卡片里），固定 4 列两排对称，窄屏自动降为 2 列 / 1 列。
- **服务器状态文案**：看板「服务器状态」卡片与 `/wd_sys` 输出里的「AstrBot 进程」统一改称「主进程」（英文 `Main process`），指代与数据不变。

### 修复

- 修复设置页保存地址 / Token / 群号后，群事件巡检器仍沿用旧配置的问题，现在保存即按新配置重建。
- 修复看板「网络吞吐」把实时速率显示成百分比（如 `↑ 2531990.0%`）的问题：脚本里 `fmtRate` 被 Token 用量面板的同名函数覆盖（后者把小数 ×100 加 `%`），现将用量命中率格式化改名为 `fmtHitRate`，网络速率恢复为 `KB/s` 等字节速率显示。
- 修复邮件告警实际发不出去的问题：邮件渠道原本依赖第三方 `aiosmtplib`，容器重建或直接解压部署时不会被自动安装，导致启动报依赖缺失且发送失败；现改用标准库 `smtplib` 配合 `asyncio.to_thread` 发送（支持 SSL / STARTTLS / 明文，行为不变），`requirements.txt` 仅保留 `httpx`。
- 清理未引用代码与文案：删除 `store.clear_undelivered`、`probe.note_group_message`、`watch_mixin._escalate_due`、`platform_health.ONEBOT_ADAPTERS` 以及中英文各 5 个无引用文案键（`cmd_pending`、`notifier_email_ok`、`notifier_webhook_ok`、`notifier_platform_ok`、`undelivered_saved`）。

### 升级说明

- 从 1.4.0 直接覆盖安装即可，已有配置与统计数据保留；`http_token` 默认留空，行为与之前一致；`balance_enable` 默认开启，只读取 AstrBot 已配置的模型提供商并调用对应厂商余额接口，不需要可在设置关闭；`usage_enable` 默认开启，只读本地统计账本，每日 / 每周用量推送默认关闭，需要时在设置里开启。本机仅监听 `127.0.0.1` 且未启用鉴权时无需填写；跨容器或远程部署需配置 Token。安装包、SHA-256 校验和与已知问题见 [Releases](https://github.com/listensu/astrbot_plugin_watchdog/releases)。

## 📮 问题反馈

有问题请发 [Issues](https://github.com/listensu/astrbot_plugin_watchdog/issues) 或者加群：

- QQ 群：[点击链接加入群聊【推送测试群】](https://qm.qq.com/q/lI9hEhZWfe)

## 📄 许可证

本项目基于 **AGPL-3.0** 开源（见 `LICENSE`）。如果它帮你少熬了一次夜，欢迎点个 Star。
