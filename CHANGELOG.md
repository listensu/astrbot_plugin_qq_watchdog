# 更新日志

本文件记录「QQ 看门狗」插件的主要版本更新，最新版本排在最前。
完整变更与安装包校验见 [GitHub Releases](https://github.com/listensu/astrbot_plugin_watchdog/releases)。

版本号规则：大更新升 MAJOR，新功能/小更新升 MINOR，修复/文档/打包升 PATCH。

## v1.4.0 — 2026-12-21

- **显示名精简**：`display_name` 由「QQ 看门狗」改为「看门狗监控」。
- **仓库改名**：GitHub 仓库由 `listensu/astrbot_plugin_qq_watchdog` 改名为 `listensu/astrbot_plugin_watchdog`（旧地址自动跳转）；`metadata.yaml` 的 `repo` 与 README/文档链接已同步。
- **服务器状态**：状态看板顶部新增「服务器状态」面板——主机 CPU / 内存 / 磁盘（数据分区）使用率与进度条、AstrBot 进程内存 / CPU / 线程 / 运行时长、网络收发速率与累计流量、主机运行时长；仅 Linux / macOS 显示 1/5/15 分钟负载均值（Windows 不显示）；`/metrics` 新增 `astrbot_watchdog_system_*` / `astrbot_watchdog_process_*` / `astrbot_watchdog_net_*` 指标；环境缺少 psutil 时自动降级，不影响看板其他功能。
- **帮助排版**：`/wd_help` 改为分组分行显示（查看 / 操作 / 中文别名），每条命令附简短说明，并按会话语言自动切换中英文。
- **服务器状态命令**：新增 `/wd_sys`（中文别名 `/看门狗系统`）——聊天中查看服务器 CPU / 内存 / 磁盘、AstrBot 进程 CPU / 内存 / 线程 / 运行时长、网络速率与累计流量、插件数据目录大小。
- **计划维护窗口**：新增 `maintenance_windows`（定时静默），支持 `YYYY-MM-DD HH:MM-HH:MM`、`MM-DD HH:MM-HH:MM` 与显式起止区间；窗口内暂停所有告警（含紧急），仍正常探活并记录状态/统计；看板显示维护静默状态。
- **Webhook 自定义模板与签名**：新增 `webhook_template`（`$title` `$text` `$content` `$timestamp`，非法模板自动回退预设）与 `webhook_sign_enable`（`X-Watchdog-Timestamp` + `X-Watchdog-Signature: sha256=HMAC(secret, 时间戳.紧凑JSON正文)`）。
- **每周周报**：新增 `weekly_summary_enable` / `weekly_summary_weekday` / `weekly_summary_time`，每周指定星期推送近 7 天与近 30 天可用率、掉线次数与离线时长。
- **断网归因**：新增 `connectivity_check_enable` / `connectivity_check_urls` / `connectivity_timeout`；掉线时探测本机外网，区分「被监控端/适配器异常」与「本机断网」，写入告警「原因判定」、模板 `{cause}`、聚合告警与看板目标标签；每个离线周期只探测一次。
- **看板趋势图**：状态看板新增「运行趋势」面板——CPU / 内存使用率历史折线（每轮探活采样一次，保留最近 240 点）与近 7 天可用率柱状图。
- **默认探活更灵敏**：`probe_interval` 默认 30 → 10 秒、`probe_timeout` 默认 5 → 3 秒，掉线判定由约 90 秒缩短到约 30 秒（`offline_threshold=3` 时），恢复判定约 20 秒；既有配置中已显式保存的值不受影响。

## v1.3.1 — 2026-12-19

- **性能优化**：状态文件（`state.json`）改紧凑 JSON 并加内存缓存、按周期刷盘，体积约省 31%、巡检期磁盘 I/O 大幅下降；关键状态写入仍即时原子落盘。统计自动清理失效目标桶与过期天数据（保留 60 天、桶上限 64）。
- **依赖精简**：移除未使用的 `aiohttp`，仅保留 `httpx` / `aiosmtplib`，安装更轻。
- **结构优化**：`main.py` 拆分为 `utils.py` + 配置/巡检/告警/看板四个 Mixin（行为不变，单文件 -65%），新增命令绑定回归测试防止命令静默失效；发布包白名单同步为 27 文件。
- **文档**：README 新增「问题反馈」渠道（GitHub Issues / QQ 群）；新增 `CHANGELOG.md` 供插件市场展示更新日志。

## v1.3.0 — 2026-12-19

- **告警链路（推荐用法）**：默认「官方机器人平台会话优先 → 邮件 → Webhook 兜底」。监控 aiocqhttp 掉线时，告警从官方机器人（`qq_official`）独立连接发出，不再依赖已断开的被监控端；渠道默认顺序改为 `platform → email → webhook`。
- **开箱最优默认值**：持续离线提醒 1800 秒（每 30 分钟一次，附已离线时长）、抖动抑制窗口 300 秒（5 分钟内 3 次抖动只报一条）、夜间静默 `23:00-07:00`（紧急升级告警不受限）、升级渠道与启用渠道对齐。
- **状态看板重做**：深色蓝色主题卡片布局，修复桥接脚本加载时序导致的按钮无响应，支持立即探测/确认/静默/测试告警/立即探活一轮；新增同风格「设置」页，可在看板内修改全部配置项并即时生效，选项型列表自动忽略历史脏值。
- **完善监控与告警**：多目标与通用服务（HTTP/TCP）探活、每日摘要、抖动抑制、多级升级链、多目标聚合、ACK、持续离线提醒、未送达自动退避补发、群事件检测、账号登录态/群活跃度检查、告警按钮与自定义模板。
- **渠道增强**：渠道熔断与重试、Webhook 12 种预设、模板占位符校验与 `/wd_check` 配置自检（含 QQ 官方群会话缓存检查）、`/wd_export` 脱敏导出、Prometheus `/metrics`。
- **指令与配置**：新增中文 `/看门狗*` 命令别名、`/wd_history` `/wd_stats` `/wd_report` `/wd_list` `/wd_diag`；配置中英文 i18n、扁平字段条件显示、渠道多选内联复选框。
- **工程化**：145 条单测、ruff/mypy/覆盖率 CI、按白名单打包 zip 与 Release 工作流；打包强制 LF 行尾与固定 zip 时间戳，本地与 CI 产物字节一致。

## v1.2.0 — 2026-12-19

官方规范整改全量落地：

- 绑定关系改用官方 KV 存储。
- 接入官方 i18n（`zh-CN` / `en-US`），配置项中英文提示齐全。
- 补齐插件 logo（256×256）。
- UMO 稳定性检测与会话解析对齐框架约定。
- `metadata.yaml`、logger、版本号格式对齐市场规范（`version` 不带 `v` 前缀）。
- 新增 `/wd_code` 授权码 MD5 指纹校验，持久化不落明文。

## v1.1.3 — 2026-12-19

- 移除数据目录回退路径，持久化始终使用 `StarTools.get_data_dir(self.name)`，避免多实例/多环境下数据串位。

## v1.1.2 — 2026-12-19

- `metadata.yaml` 的 `repo` 占位符改为真实 GitHub 仓库地址。
- 首次发布到 GitHub 并创建 Release。

## v1.1.1 — 2026-12-19

- 修复多机器人并存时实例 ID 误报（告警张冠李戴）的问题。
- 建立版本管理约定（语义化版本 + 发布检查清单）。

## v1.1.0 — 2026-12-19

- 新增 `/wd_probe` 即时探测命令，无需等待周期巡检即可手动触发一次探活。

## v1.0.0 — 2026-12-18

- 配置体验优化：字段扁平化 + 条件表单显示，WebUI 配置更易用。
- ⚠️ 配置结构不兼容，旧 `channels` 嵌套键需迁移为扁平字段。

## v0.1.0 — 2026-12-18

- 初始 MVP：监控 QQ（OneBot v11 / aiocqhttp）平台端在线状态。
- 掉线 / 恢复时通过邮件、Webhook、平台会话多渠道告警。
