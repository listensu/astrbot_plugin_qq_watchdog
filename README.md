# 🔭 QQ 看门狗 · astrbot_plugin_qq_watchdog

[![AstrBot](https://img.shields.io/badge/AstrBot-4.30.0%2B-27a7d8)](https://github.com/AstrBotDevs/AstrBot)
[![Release](https://img.shields.io/github/v/release/listensu/astrbot_plugin_qq_watchdog?color=27a7d8&label=Release)](https://github.com/listensu/astrbot_plugin_qq_watchdog/releases/latest)
[![License: AGPL-3.0](https://img.shields.io/badge/License-AGPL--3.0-blue.svg)](https://opensource.org/licenses/AGPL-3.0)

[**下载最新 zip / 查看 Release →**](https://github.com/listensu/astrbot_plugin_qq_watchdog/releases/latest)

监控 AstrBot 的 QQ 机器人（OneBot v11 / `aiocqhttp` 等平台实例）是否在线，掉线时优先通过官方机器人（平台会话）推送告警、邮件与 Webhook 兜底，恢复时通知你。带连续失败防抖、告警冷却、静默时段与心跳兜底，避免网络抖动误报。

## ✨ 功能

- **探活**：平台实例 `get_status` → HTTP `/get_status` → 消息心跳自动降级；可选账号登录态（`check_login_info`）与群活跃度（`watch_groups`）检查；连续失败 3 次判掉线，连续成功 2 次判恢复。
- **多目标**：`watch_targets` 可同时监控多个平台实例，各自独立状态机、告警与统计；`service_targets` 可顺带监控 HTTP / TCP 服务（`名称=http://...` 或 `名称=tcp://...`）。
- **告警渠道**：平台会话（`qq_official` / `webchat`，推荐首选）、邮件（SMTP）、Webhook；支持按序降级、并行广播、单渠道重试与连续失败熔断；全部失败时告警落盘补发（含 `/wd_resend`）。
- **Webhook 预设**：`generic` / `wecom` / `dingtalk` / `feishu` / `bark` / `pushplus` / `serverchan` / `discord` / `slack` / `telegram` / `gotify` / `ntfy`，群机器人填 `webhook_secret` 自动加签。
- **告警体验**：冷却与静默时段、持续离线提醒（`repeat_alert_interval`）、抖动抑制（`flap_window` / `flap_hits`）、多目标聚合、ACK 确认（`/wd_ack`）与单级/多级升级链（`escalate_after` / `escalate_stages`）、每日定时摘要、告警按钮（QQ 官方平台私聊/群消息）。
- **群事件**：`check_group_events` 检测被移出群、群解散、被禁言及恢复。
- **运维工具**：`/wd_probe` `/wd_list` `/wd_history` `/wd_stats` `/wd_report` `/wd_check` `/wd_diag` `/wd_export` 及 Prometheus `/metrics`。
- **WebUI**：扁平配置表单（渠道开关条件显示、授权码掩码、中英文案）；内置「状态看板」插件视图（深色蓝色主题），可查看目标/事件并执行探测、确认、静默等操作，另有同风格「设置」页可直接改配置、保存即生效。

> 第一次用：装好后确认 `watch_target`（默认 `aiocqhttp` 即可，多实例建议用 `/wd_probe` 核对实例 ID），在 WebUI 打开一个告警渠道填好参数，用 `/wd_test email` 等验证送达，再 `/wd_status` 看状态即可。其余阈值都有默认值。

## 📦 安装

1. 将 `astrbot_plugin_qq_watchdog.zip` 上传到 AstrBot WebUI → 插件管理；或把整个目录放入 `data/plugins/`（目录名必须为 `astrbot_plugin_qq_watchdog`）。
2. 重启 AstrBot 或重载插件。
3. 依赖：`httpx`、`aiosmtplib`（`httpx` 随 AstrBot 主环境已有，启用邮件需安装 `aiosmtplib`）。

## 🛠️ 快速配置

WebUI → 插件管理 → QQ 看门狗 → 插件配置，常用项如下（完整项与说明见配置表单，所有项均有默认值）。也可在状态看板顶部切到「设置」页修改，保存后立即生效，无需重载插件。

| 配置 | 默认 | 说明 |
| --- | --- | --- |
| `watch_target` | `aiocqhttp` | 适配器类型名或平台实例 ID；填错会误判离线，用 `/wd_probe` 核对 |
| `watch_targets` | `[]` | 多目标列表，非空时覆盖 `watch_target` |
| `probe_interval` / `probe_timeout` | 30 / 5 | 探活周期与单次超时（秒） |
| `offline_threshold` / `online_threshold` | 3 / 2 | 判掉线 / 判恢复的连续次数 |
| `alert_cooldown` / `heartbeat_timeout` | 600 / 120 | 告警冷却、心跳超时（秒） |
| `http_status_url` | 空 | 协议端 HTTP `/get_status` 地址，可选 |
| `email_enable` 等 | 关 | 兜底渠道：填 SMTP 服务器（QQ 邮箱 `smtp.qq.com`）、端口（465/SSL 或 587/STARTTLS）、账号、**授权码**（非登录密码）、收件人 |
| `webhook_enable` / `webhook_url` / `webhook_secret` / `webhook_type` | 关 / 空 | Webhook 开关、地址、签名密钥与预设类型 |
| `platform_enable` / `platform_channel` / `platform_umo` | 关 / `webchat` / 空 | 平台会话告警（推荐首选）；也可用 `/wd_bind <渠道>` 绑定当前会话 |
| `repeat_alert_interval` / `flap_window` / `flap_hits` | 1800 / 300 / 3 | 持续离线每 30 分钟提醒一次；5 分钟窗口内掉线 3 次判抖动只发一条 |
| `quiet_hours` / `quiet_weekdays` / `quiet_dates` | `23:00-07:00` / 空 / 空 | 静默时段及生效星期/日期；默认夜间静默，紧急告警仍送达（`quiet_urgent_exception`） |
| `escalate_after` / `escalate_channels` | 0 / `platform,email` | 未确认升级时长（0=关闭）与升级渠道（默认随主渠道：平台优先、邮件兜底） |
| `admins_only` | `true` | 指令仅管理员可用，建议保持开启 |

**平台会话与 QQ 官方机器人（推荐首选）**：告警优先走官方机器人推送——被监控的 NapCat/适配器掉线后，官方机器人的连接独立于它，告警仍能送达。AstrBot v4.30.5 的 `qq_official` / `qq_official_webhook` 已支持主动推送——私聊可直接发送；群聊需机器人先在该群收到过消息（缓存 `scene="group"` / `msg_id`）且受官方主动消息权限/配额限制。`context.send_message()` 返回值无法完全感知适配器跳过，请用 `/wd_test platform` 实测并搭配邮件或 Webhook 兜底。`/wd_check` 会校验绑定、UMO 格式、实例与群会话缓存。

## 📝 指令

默认仅管理员可用（`admins_only=true`），英文与中文命令等价：

| 指令 | 说明 |
| --- | --- |
| `/wd_status` · `/看门狗状态` | 查看目标状态、连续失败/成功、最近探活、今日掉线与未送达、渠道健康 |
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
- 告警模板支持占位符：`{event} {target} {time} {reason} {failures} {action} {duration} {flap_count} {flap_window} {level}`；汇总模板用 `{time} {lines} {n} {event}`。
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
python -m pytest tests/ -q          # 156 passed
python -m ruff check --isolated --no-cache .
python -m ruff format --isolated --no-cache --check .
```

CI 见 `.github/workflows/ci.yml`：ruff、核心模块 mypy、白名单打包校验、AstrBot 环境 pytest + 覆盖率门槛（70%）；推送 `v*` tag 时 `release.yml` 自动打包并创建 Release。插件结构：`main.py`（指令/生命周期）、`utils.py` 与 `config_mixin.py`/`watch_mixin.py`/`alert_mixin.py`/`web_mixin.py`（配置/巡检/告警/看板）、`probe.py`（探活）、`state_machine.py`、`dispatcher.py`、`store.py`、`group_watch.py`、`i18n.py`、`notifiers/`、`views/status/index.html`、`scripts/build_zip.py`、`tests/`。

## 📜 更新日志

当前版本：`1.3.1`（2026-12-19，详见 [Releases](https://github.com/listensu/astrbot_plugin_qq_watchdog/releases) 与 [CHANGELOG.md](CHANGELOG.md)）

- **性能优化**：状态文件改紧凑 JSON 并加内存缓存、按周期刷盘（`state.json` 体积约省 31%，巡检期磁盘 I/O 大幅下降）；统计自动清理失效目标桶与过期天数据。
- **依赖精简**：移除未使用的 `aiohttp`，仅保留 `httpx` / `aiosmtplib`，安装更轻。
- **结构优化**：`main.py` 拆分为 `utils.py` + 配置/巡检/告警/看板四个 Mixin（行为不变，单文件 -65%），并新增命令绑定回归测试防止拆分导致命令静默失效。
- **文档**：新增问题反馈渠道（Issues / QQ 群）。

### 历史版本（1.3.0）

- **告警链路（推荐用法）**：默认「官方机器人平台会话优先 → 邮件 → Webhook 兜底」。监控 aiocqhttp 掉线时，告警从官方机器人（`qq_official`）独立连接发出，不再依赖已断开的被监控端；渠道默认顺序改为 `platform → email → webhook`。
- **开箱最优默认值**：持续离线提醒 1800 秒（每 30 分钟一次，附已离线时长）、抖动抑制窗口 300 秒（5 分钟内 3 次抖动只报一条）、夜间静默 `23:00-07:00`（紧急升级告警不受限）、升级渠道与启用渠道对齐。
- **状态看板重做**：深色蓝色主题卡片布局，修复桥接脚本加载时序导致的按钮无响应，支持立即探测/确认/静默/测试告警/立即探活一轮；新增同风格「设置」页，可在看板内修改全部配置项并即时生效，选项型列表自动忽略历史脏值。
- **完善监控与告警**：多目标与通用服务（HTTP/TCP）探活、每日摘要、抖动抑制、多级升级链、多目标聚合、ACK、持续离线提醒、未送达自动退避补发、群事件检测、账号登录态/群活跃度检查、告警按钮与自定义模板。
- **渠道增强**：渠道熔断与重试、Webhook 12 种预设、模板占位符校验与 `/wd_check` 配置自检（含 QQ 官方群会话缓存检查）、`/wd_export` 脱敏导出、Prometheus `/metrics`。
- **指令与配置**：新增中文 `/看门狗*` 命令别名、`/wd_history` `/wd_stats` `/wd_report` `/wd_list` `/wd_diag`；配置中英文 i18n、扁平字段条件显示、渠道多选内联复选框。
- **工程化**：ruff/mypy/覆盖率 CI、按白名单打包 zip 与 Release 工作流；打包强制 LF 行尾与固定 zip 时间戳，本地与 CI 产物字节一致。

## 📮 问题反馈

有问题请发 [Issues](https://github.com/listensu/astrbot_plugin_qq_watchdog/issues) 或者加群：

- QQ 群：[点击链接加入群聊【推送测试群】](https://qm.qq.com/q/lI9hEhZWfe)

## 📄 许可证

本项目基于 **AGPL-3.0** 开源（见 `LICENSE`）。如果它帮你少熬了一次夜，欢迎点个 Star。
