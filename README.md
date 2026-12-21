# 🔭 看门狗 · astrbot_plugin_qq_watchdog

[![AstrBot](https://img.shields.io/badge/AstrBot-4.30.0%2B-27a7d8)](https://github.com/AstrBotDevs/AstrBot)
[![Release](https://img.shields.io/github/v/release/listensu/astrbot_plugin_watchdog?color=27a7d8&label=Release)](https://github.com/listensu/astrbot_plugin_watchdog/releases/latest)
[![License: AGPL-3.0](https://img.shields.io/badge/License-AGPL--3.0-blue.svg)](https://opensource.org/licenses/AGPL-3.0)

[**下载最新 zip / 查看 Release →**](https://github.com/listensu/astrbot_plugin_watchdog/releases/latest)

监控 AstrBot 的 QQ 机器人（OneBot v11 / `aiocqhttp` 等平台实例）是否在线，掉线时优先通过官方机器人（平台会话）推送告警、邮件与 Webhook 兜底，恢复时通知你。带连续失败防抖、告警冷却、静默时段与心跳兜底，避免网络抖动误报。

## ✨ 功能

- **探活**：平台实例 `get_status` → HTTP `/get_status` → 消息心跳自动降级；可选账号登录态（`check_login_info`）与群活跃度（`watch_groups`）检查；连续失败 3 次判掉线，连续成功 2 次判恢复。
- **多目标**：`watch_targets` 可同时监控多个平台实例，各自独立状态机、告警与统计；`service_targets` 可顺带监控 HTTP / TCP 服务（`名称=http://...` 或 `名称=tcp://...`）。
- **告警渠道**：平台会话（`qq_official` / `webchat`，推荐首选）、邮件（SMTP）、Webhook；支持按序降级、并行广播、单渠道重试与连续失败熔断；全部失败时告警落盘补发（含 `/wd_resend`）。
- **Webhook 预设**：`generic` / `wecom` / `dingtalk` / `feishu` / `bark` / `pushplus` / `serverchan` / `discord` / `slack` / `telegram` / `gotify` / `ntfy`，群机器人填 `webhook_secret` 自动加签；支持 `webhook_template` 自定义 JSON 请求体模板与 `webhook_sign_enable` HMAC-SHA256 签名（`X-Watchdog-Timestamp` / `X-Watchdog-Signature`）。
- **告警体验**：冷却与静默时段、计划维护窗口（`maintenance_windows`，窗口内暂停全部告警含紧急）、持续离线提醒（`repeat_alert_interval`）、抖动抑制（`flap_window` / `flap_hits`）、多目标聚合、ACK 确认（`/wd_ack`）与单级/多级升级链（`escalate_after` / `escalate_stages`）、每日定时摘要与每周周报（`weekly_summary_*`）、告警按钮（QQ 官方平台私聊/群消息）。
- **群事件**：`check_group_events` 检测被移出群、群解散、被禁言及恢复。
- **运维工具**：`/wd_sys` `/wd_probe` `/wd_list` `/wd_history` `/wd_stats` `/wd_report` `/wd_check` `/wd_diag` `/wd_export` 及 Prometheus `/metrics`。
- **服务器状态**：状态看板顶部展示主机 CPU / 内存 / 磁盘（数据分区）使用率与进度条、AstrBot 进程内存 / CPU / 线程 / 运行时长、网络实时收发速率与累计流量、主机运行时长；Linux/macOS 额外显示 1/5/15 分钟负载均值（Windows 不显示）；`/metrics` 同步输出系统与进程指标（`astrbot_watchdog_system_*`、`astrbot_watchdog_process_*`、`astrbot_watchdog_net_*`）。聊天里可发 `/wd_sys`（`/看门狗系统`）随时查看主机 CPU / 内存 / 磁盘、AstrBot 进程占用、网络速率与插件数据目录大小。
- **运行趋势**：状态看板新增「运行趋势」面板——CPU / 内存使用率历史折线（每轮探活采样一个点，保留最近 240 点）与近 7 天可用率柱状图。
- **断网归因**：检测到掉线时探测本机外网连通性（`connectivity_check_*`），区分「被监控端/适配器异常」与「本机断网」，写入告警正文「原因判定」、模板 `{cause}`、聚合告警与看板目标标签；每个离线周期只探测一次。
- **WebUI**：扁平配置表单（渠道开关条件显示、授权码掩码、中英文案）；内置「状态看板」插件视图（深色蓝色主题），可查看目标/事件并执行探测、确认、静默等操作，另有同风格「设置」页可直接改配置、保存即生效。

> 第一次用：装好后确认 `watch_target`（默认 `aiocqhttp` 即可，多实例建议用 `/wd_probe` 核对实例 ID），在 WebUI 打开一个告警渠道填好参数，用 `/wd_test email` 等验证送达，再 `/wd_status` 看状态即可。其余阈值都有默认值。

## 📦 安装

1. 将 `astrbot_plugin_qq_watchdog.zip` 上传到 AstrBot WebUI → 插件管理；或把整个目录放入 `data/plugins/`（目录名必须为 `astrbot_plugin_qq_watchdog`）。
2. 重启 AstrBot 或重载插件。
3. 依赖：`httpx`、`aiosmtplib`（`httpx` 随 AstrBot 主环境已有，启用邮件需安装 `aiosmtplib`）。

## 🛠️ 快速配置

WebUI → 插件管理 → 看门狗 → 插件配置，常用项如下（完整项与说明见配置表单，所有项均有默认值）。也可在状态看板顶部切到「设置」页修改，保存后立即生效，无需重载插件。

| 配置 | 默认 | 说明 |
| --- | --- | --- |
| `watch_target` | `aiocqhttp` | 适配器类型名或平台实例 ID；填错会误判离线，用 `/wd_probe` 核对 |
| `watch_targets` | `[]` | 多目标列表，非空时覆盖 `watch_target` |
| `probe_interval` / `probe_timeout` | 10 / 3 | 探活周期与单次超时（秒） |
| `offline_threshold` / `online_threshold` | 3 / 2 | 判掉线 / 判恢复的连续次数 |
| `alert_cooldown` / `heartbeat_timeout` | 600 / 120 | 告警冷却、心跳超时（秒） |
| `http_status_url` | 空 | 协议端 HTTP `/get_status` 地址，可选（看板「设置」页可点「自动检测」扫描本机 3000/3001/5700/6700 端口） |
| `email_enable` 等 | 关 | 兜底渠道：填 SMTP 服务器（QQ 邮箱 `smtp.qq.com`）、端口（465/SSL 或 587/STARTTLS）、账号、**授权码**（非登录密码）、收件人；授权码获取见下文 |
| `webhook_enable` / `webhook_url` / `webhook_secret` / `webhook_type` | 关 / 空 | Webhook 开关、地址、签名密钥与预设类型 |
| `webhook_template` / `webhook_sign_enable` | 空 / 关 | 自定义 JSON 模板（`$title` `$text` `$content` `$timestamp`）与 HMAC 签名头 |
| `platform_enable` / `platform_channel` / `platform_umo` | 关 / `webchat` / 空 | 平台会话告警（推荐首选）；也可用 `/wd_bind <渠道>` 绑定当前会话 |
| `repeat_alert_interval` / `flap_window` / `flap_hits` | 1800 / 300 / 3 | 持续离线每 30 分钟提醒一次；5 分钟窗口内掉线 3 次判抖动只发一条 |
| `quiet_hours` / `quiet_weekdays` / `quiet_dates` | `23:00-07:00` / 空 / 空 | 静默时段及生效星期/日期；默认夜间静默，紧急告警仍送达（`quiet_urgent_exception`） |
| `maintenance_windows` | 空 | 计划维护窗口（如 `2026-12-25 02:00-03:00`，逗号/换行分隔）；窗口内暂停所有告警但仍探活与统计 |
| `weekly_summary_enable` / `weekly_summary_weekday` / `weekly_summary_time` | 关 / `mon` / `09:00` | 每周定时周报（近 7 天与近 30 天可用率/掉线次数/离线时长） |
| `connectivity_check_enable` / `connectivity_check_urls` / `connectivity_timeout` | 开 / 内置两地址 / 3 | 掉线归因：探测本机外网连通性并写入告警「原因判定」与看板 |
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

### 🔌 如何设置协议端 HTTP 服务（可选，推荐）

`http_status_url` 是第二种探活方式（HTTP `GET /get_status`），也是账号登录态复核（`check_login_info`）、群事件检测（`check_group_events`）与看板「自动检测」的基础。留空也能靠「平台适配器接口 + 消息心跳」监控；填了之后可以直接向协议端确认 QQ 是否在线，判定更准确。

**以 NapCat（OneBot v11）为例：**

1. 打开 NapCat WebUI（默认 `http://127.0.0.1:6099`），进入 **网络配置**。
2. 在 **HTTP 服务器** 下点 **新建**，按下表填写：

| 配置项 | 建议值 | 说明 |
| --- | --- | --- |
| 名称 | `watchdog-http` | 任意，仅作标识 |
| 启用 | 开 | 不启用则端口不监听 |
| Host | `127.0.0.1` | 只监听本机最安全；协议端与 AstrBot 不在同一台机器时填 `0.0.0.0`，并自行用防火墙限制来源 |
| 端口 | `3000` | 看板「自动检测」默认扫描 `3000 / 3001 / 5700 / 6700`；用其他端口也可以手动填 |
| 消息格式 | `array`（或 `string`） | 不影响 `/get_status` 与 `get_login_info` |
| Token | **留空** | 看门狗 HTTP 请求不带鉴权头，填了 Token 会返回 401 / 403；配合仅监听 `127.0.0.1` 即可保证安全 |

3. 保存（NapCat 一般热生效，无需重启），浏览器访问 `http://127.0.0.1:3000/get_status`，应返回类似 `{"status":"ok","retcode":0,"data":{"online":true,"good":true}}` 的 JSON；返回 404 / 401 说明服务未开启、端口不对或填了 Token。
4. 回到 AstrBot 看板「设置 → 监控与探活」，在 `http_status_url` 旁点 **自动检测**——扫描本机 `3000 / 3001 / 5700 / 6700` 端口，识别到 OneBot 风格 JSON 后自动填入首个可用地址（如 `http://127.0.0.1:3000/get_status`），并列出全部候选（在线 / 离线、延迟，点击可切换）；也可以直接手动填写该地址，保存即生效。
5. 验证：`/wd_probe` 查看探活方式与原因，`/wd_check` 复核配置。

> **更严格复核登录态（可选）**：开启 `check_login_info` 后，基础探活成功还会调用同地址的 `get_login_info`，拿不到 `user_id` 即判异常，可识别「HTTP 接口在线但 QQ 已被挤下线」；该检查依赖 `http_status_url`。

> 其他 OneBot v11 协议端（Lagrange.OneBot、LLOneBot、go-cqhttp 等）同理：开启 HTTP 服务、记下端口，按 `http://<host>:<port>/get_status` 填写即可；若协议端强制 Token 鉴权，看门狗当前无法携带鉴权头，请为该服务单独留空 Token 并限制监听地址。

## 📝 指令

默认仅管理员可用（`admins_only=true`），英文与中文命令等价：

| 指令 | 说明 |
| --- | --- |
| `/wd_status` · `/看门狗状态` | 查看目标状态、连续失败/成功、最近探活、今日掉线与未送达、渠道健康 |
| `/wd_sys` · `/看门狗系统` | 查看服务器状态：主机 CPU / 内存 / 磁盘、AstrBot 进程 CPU / 内存 / 线程、网络速率、插件数据目录占用 |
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
- 告警模板支持占位符：`{event} {target} {time} {reason} {failures} {action} {duration} {flap_count} {flap_window} {level} {cause}`；汇总模板用 `{time} {lines} {n} {event}`。
- **授权码安全**：邮箱授权码在 WebUI 掩码显示，但会由框架明文写入 `data/config/astrbot_plugin_qq_watchdog_config.json`，提交仓库或截图前请检查；插件自身只保存 MD5 指纹。
- 建议不要关闭 `admins_only`；渠道优先级推荐「平台会话（官方机器人）优先、邮件兜底」，不要只配单一渠道；告警收件人先填自己邮箱测试。

## ⚠️ 兼容与升级

- 需要 **AstrBot 4.30.0+**（已在 4.30.5 验证）、Python 3.10+；网络请求全部异步（`httpx` / `aiosmtplib`）。
- v4.30.5 多机器人环境里 `meta.id` 是实例 ID，`aiocqhttp` 是适配器类型名；`watch_target` 两者都可填，插件会优先精确匹配实例 ID。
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
python -m pytest tests/ -q          # 193 passed
python -m ruff check --isolated --no-cache .
python -m ruff format --isolated --no-cache --check .
```

CI 见 `.github/workflows/ci.yml`：ruff、核心模块 mypy、白名单打包校验、AstrBot 环境 pytest + 覆盖率门槛（70%）；推送 `v*` tag 时 `release.yml` 自动打包并创建 Release。插件结构：`main.py`（指令/生命周期）、`utils.py` 与 `config_mixin.py`/`watch_mixin.py`/`alert_mixin.py`/`web_mixin.py`（配置/巡检/告警/看板）、`probe.py`（探活）、`state_machine.py`、`dispatcher.py`、`store.py`、`group_watch.py`、`i18n.py`、`notifiers/`、`sysinfo.py`（服务器状态采集）、`views/status/index.html`、`scripts/build_zip.py`、`tests/`。

## 📜 更新日志

当前版本：`1.4.0`（2026-12-21，详见 [Releases](https://github.com/listensu/astrbot_plugin_watchdog/releases) 与 [CHANGELOG.md](CHANGELOG.md)）

> 本表**只保留当前版本**；完整历史见 [CHANGELOG.md](CHANGELOG.md)。纯文档更新不记入本表。

**看门狗重大更新，看门狗一定得要可以看门。**

> 一只合格的看门狗不能只会叫，更要真的能「看门」：**看得见**——看板新增服务器状态面板与运行趋势图，聊天里 `/wd_sys` 随时查，设置页还能一键自动检测 OneBot HTTP 地址；**守得住**——默认探活提速到 10 秒、维护窗口定时静默、每周周报定时汇报；**叫得准**——断网归因区分「适配器异常」与「本机断网」，Webhook 支持自定义模板与 HMAC 签名。

### 新增

- **服务器状态面板**：状态看板顶部新增「服务器状态」——主机 CPU / 内存 / 磁盘（数据分区）使用率与进度条、AstrBot 进程内存 / CPU / 线程 / 运行时长、网络实时收发速率与累计流量、主机运行时长；仅 Linux / macOS 显示 1 / 5 / 15 分钟负载均值（Windows 不显示）；`/metrics` 新增 `astrbot_watchdog_system_*`、`astrbot_watchdog_process_*`、`astrbot_watchdog_net_*` 指标；环境缺少 `psutil` 时自动降级，不影响监控与告警。
- **服务器状态命令 `/wd_sys`**：中文别名 `/看门狗系统`，在聊天里直接查看主机 CPU / 内存 / 磁盘、AstrBot 进程 CPU / 内存 / 线程 / 运行时长、网络速率与累计流量、插件数据目录大小。
- **看板「运行趋势」面板**：CPU / 内存使用率历史折线（每轮探活采样一点，内存环形缓冲保留最近 240 点）与近 7 天每日可用率柱状图；看板顶部同时显示「维护静默至 …」提示。
- **OneBot HTTP 地址一键自动检测**：看板「设置 → 监控与探活」的 `http_status_url` 旁新增「自动检测」按钮——并发扫描本机 `3000 / 3001 / 5700 / 6700` 端口的 `/get_status`，识别 OneBot 风格 JSON 后自动填入首个可用地址，并列出全部候选（在线 / 离线、延迟，点击可切换）。
- **断网归因**：检测到掉线时探测本机外网连通性，自动区分「适配器异常（`target_only`）」「本机断网（`host_network`）」「原因未判定（`unknown`）」，写入告警正文「原因判定」、自定义模板 `{cause}`、聚合告警逐行原因与看板目标标签；每个离线周期只探测一次，恢复后自动清空。
- **计划维护窗口**：新增 `maintenance_windows`（定时静默），支持 `YYYY-MM-DD HH:MM-HH:MM`、`MM-DD HH:MM-HH:MM` 与显式跨日起止，结束不晚于开始时自动顺延到次日；窗口内暂停**全部**告警（含紧急升级与持续提醒），但仍照常探活、记录状态与统计；`/wd_check` 同步校验格式。
- **每周周报**：新增 `weekly_summary_enable` / `weekly_summary_weekday` / `weekly_summary_time`（默认周一 09:00），到点推送各目标近 7 天与近 30 天可用率、掉线次数与离线时长；按日去重，与每日摘要统一调度、互不影响。
- **Webhook 自定义模板与 HMAC 签名**：新增 `webhook_template`——支持 `$title` `$text` `$content` `$timestamp` 占位符，按 JSON 字符串安全转义，模板非法时自动回退预设类型；新增 `webhook_sign_enable`——开启后带 `X-Watchdog-Timestamp` 与 `X-Watchdog-Signature: sha256=HMAC-SHA256(secret, "<ts>.<紧凑JSON正文>")`，发送字节与签名内容一致，接收端可直接复算校验。
- **`/wd_help` 分组排版**：帮助信息改为分组分行（查看 / 操作 / 中文别名），每条命令附简短说明，按会话语言自动切换中英文。

### 改进

- **显示名、品牌文案与仓库统一**：插件显示名由「QQ 看门狗」改为「看门狗监控」，看板标题、告警/命令文案与 Webhook 默认标题统一为「看门狗 / Watchdog」；GitHub 仓库改名为 `listensu/astrbot_plugin_watchdog`（旧地址自动跳转），`metadata.yaml` 的 `repo` 与文档链接同步。
- **默认探活更灵敏**：`probe_interval` 默认 30 → 10 秒、`probe_timeout` 默认 5 → 3 秒；`offline_threshold=3` 时掉线判定由约 90 秒缩短到约 30 秒、恢复判定约 20 秒。已显式保存的旧配置值不受影响。
- **看板与设置页**：设置页分组纳入断网归因、Webhook 模板/签名、维护窗口与周报配置，保存即生效；目标卡片显示断网原因标签。
- **配置自检 `/wd_check`**：补充 `weekly_summary_time` 时间格式与 `maintenance_windows` 窗口格式校验。
- **`/wd_sys` 输出精简**：进程行去掉「（含本插件）」，并移除末尾「说明：…」整行。

### 修复

- 本版无独立缺陷修复条目（改动集中在新增功能与体验改进）。

### 升级说明

- 从 1.3.x 直接覆盖安装即可，已有配置与统计数据保留；新增 9 个配置项均有默认值（断网归因默认开启）。安装包、SHA-256 校验和与已知问题见 [Releases](https://github.com/listensu/astrbot_plugin_watchdog/releases)。

## 📮 问题反馈

有问题请发 [Issues](https://github.com/listensu/astrbot_plugin_watchdog/issues) 或者加群：

- QQ 群：[点击链接加入群聊【推送测试群】](https://qm.qq.com/q/lI9hEhZWfe)

## 📄 许可证

本项目基于 **AGPL-3.0** 开源（见 `LICENSE`）。如果它帮你少熬了一次夜，欢迎点个 Star。
