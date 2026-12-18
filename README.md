# astrbot_plugin_qq_watchdog · QQ 看门狗

让机器人**自己盯着自己的上线状态**：QQ（OneBot v11 / `aiocqhttp`）协议端掉线后，按配置的优先级与策略，通过邮件 / 平台会话 / Webhook 把告警送到管理员手里；恢复后再补一条通知。

掉线判定不是「一次 ping 不通就报警」——连续失败阈值、告警冷却、静默时段、消息心跳兜底都做了，避免一次网络抖动半夜把你叫醒。三种探活方式自动降级：平台实例 `get_status` → 协议端 HTTP `/get_status` → 消息心跳。

插件结构遵循 AstrBot 官方[插件开发指南](https://docs.astrbot.app/dev/star/plugin-new.html)与 helloworld 模板；告警渠道抽象参考常见的 Notifier 接口（`async send(title, text) -> bool`），没有直接复制其它项目的代码。

> 作者：listensu · 仓库：https://github.com/listensu/astrbot_plugin_qq_watchdog · 当前版本：1.2.0

---

## 和「随便写个心跳脚本」的差别

| | 心跳脚本 / 人工盯 | 本插件 |
|---|---|---|
| 判定依据 | 一次请求超时 | 三种探活降级 + 连续失败阈值（默认 3 次） |
| 抖动误报 | 常见 | 状态机防抖 + 冷却期（默认 10min） |
| 多机器人实例 | 通常写死一个 | `watch_target` 填类型名自动解析到实例 ID，或直填实例 ID |
| 通知渠道 | 一般只有一种 | 邮件 / Webhook / 平台会话，按序降级或并行广播 |
| 渠道失败 | 直接丢 | 单渠道重试 + 自动降级下一个；全失败落盘待补发 |
| 半夜打扰 | 照发 | 静默时段（掉线告警可设紧急例外）+ `/wd_mute` |
| 恢复通知 | 无 | 连续 2 次成功判恢复，走同一分发器发通知 |
| 状态留痕 | 无或刷日志 | `state.json` 记状态快照、最近 100 条事件、未送达告警 |
| 排查手段 | 看日志 | `/wd_probe` 立即探测并输出判定方式、耗时、原因、渠道健康 |

一句话：**脚本告诉你「刚才 ping 不通」，看门狗告诉你「它确实挂了、已经通知到人、现在恢复了」。**

---

## 安装

### 插件市场

在 AstrBot WebUI → 插件市场 搜索 `astrbot_plugin_qq_watchdog`（若已上架）。

### 手动

把整个目录放进 AstrBot 的 `data/plugins/`，目录名必须是 `astrbot_plugin_qq_watchdog`：

```
data/plugins/astrbot_plugin_qq_watchdog/
├── main.py                  # 主类：周期任务、命令、告警渲染、生命周期
├── state_machine.py           # 状态机 ONLINE→SUSPECT→OFFLINE→RECOVERING→ONLINE
├── probe.py                  # 三方式探活降级 + 超时控制
├── dispatcher.py              # 按序降级 / 并行广播、重试、去重
├── store.py                   # 状态/事件/未送达告警持久化
├── i18n.py                    # zh-CN / en-US 告警与回复模板
├── metadata.yaml
├── _conf_schema.json          # WebUI 配置表单
├── requirements.txt
├── logo.png
├── .astrbot-plugin/i18n/     # zh-CN.json / en-US.json（WebUI 配置文案翻译）
├── notifiers/
│   ├── base.py                #   抽象接口 async send(title, text) -> bool
│   ├── platform.py            #   A 类：context.send_message（UMO 会话）
│   ├── email.py               #   B 类：SMTP（aiosmtplib，SSL / STARTTLS）
│   └── webhook.py             #   B 类：通用 Webhook（httpx POST JSON）
└── tests/                    # 43 条单测
```

重启 AstrBot 或在 WebUI 里「重载插件」。

### 网页端 zip 安装

WebUI → 插件管理 → 上传压缩包，选 `astrbot_plugin_qq_watchdog.zip`（顶层目录为 `astrbot_plugin_qq_watchdog/`，20 个文件）。本仓库的 Release 也挂了同一份 zip。

### 依赖与协议端要求

`requirements.txt` 声明 `aiohttp` / `httpx` / `aiosmtplib`；AstrBot 主环境通常已带前两个，邮件渠道需要 `aiosmtplib`。被监控端默认是 `aiocqhttp`（OneBot v11）。

| 探活方式 | 前置条件 | 说明 |
|---|---|---|
| 平台实例 `get_status` | 平台实例已加载 | 首选；`watch_target` 解析到实际实例 ID 后调用 |
| HTTP `/get_status` | 填 `http_status_url`（如 `http://127.0.0.1:5700/get_status`） | 可选的第二方式 |
| 消息心跳 | 有消息流过被监控端 | 兜底：超过 `heartbeat_timeout` 没消息视为可疑 |

> 三种方式都不需要协议端支持扩展 API。AstrBot v4.30.5 的多机器人体系里，`meta.id` 才是实例 ID（如「绘梨衣」），`aiocqhttp` 是适配器类型名（`meta.name`）——两者都能填，见「常见问题」。

---

## 指令

默认仅管理员可用（`admins_only=true`）。

```
/wd_status                    看被监控端状态、连续失败/成功数、最近探活/告警、渠道健康度
/wd_probe                     立即跑一次真实探活并输出结果（纯诊断，不改状态/不告警）
/wd_bind <渠道>               把当前会话绑定为平台渠道（qq_official / webchat）的告警目标
/wd_test [渠道]               向指定或全部启用渠道发测试告警
/wd_mute <分钟>               临时静默 N 分钟（0 取消）
/wd_on / /wd_off              快速启用 / 停用监控
/wd_help                      命令帮助
```

`/wd_test` 的渠道名支持 `email` / `mail` / `webhook` / `platform` 及中文别名。

### `/wd_probe` 输出什么

结果（在线/离线）、判定方式（平台实例 get_status / HTTP /get_status / 心跳兜底 / 无可用方式）、耗时、失败原因、当前状态机状态与连续失败/成功数、被监控端实际实例、渠道健康与配置体检。

它是**纯诊断**：只调用 `probe.probe()` 读取结果，不推进状态机、不写盘、不触发告警，不会干扰后台的连续失败计数，也不会误触发掉线通知。

---

## 掉线是怎么判定的

```
探活成功 ──► ONLINE ──连续失败达阈值──► SUSPECT ──► OFFLINE（发下线告警）
                                                        │
                          连续成功达阈值 ◄── RECOVERING ◄──┘（发恢复通知）
```

| 参数 | 默认 | 含义 |
|---|---|---|
| `probe_interval` | 30s | 探活周期；首条告警时间 ≈ 周期 × 连续失败阈值 |
| `offline_threshold` | 3 | 连续失败多少次判掉线（防抖） |
| `online_threshold` | 2 | 连续成功多少次判恢复 |
| `alert_cooldown` | 600s | 告警后这段时间内重复失败只记录、不重复打扰 |
| `heartbeat_timeout` | 120s | 没收到被监控端消息超过此时长视为可疑；0 = 禁用 |
| `probe_timeout` | 5s | 单次网络请求最长等待 |
| `quiet_hours` | 空 | 如 `23:00-07:00`；`quiet_urgent_exception=true` 时掉线告警视为紧急仍发送 |

告警正文含事件、被监控端、本地时间、失败原因、连续失败次数、建议操作，模板可在配置里改，支持 zh-CN / en-US。

---

## 多渠道告警

配置采用**扁平字段 + 条件显示**：每个渠道一个启用开关，打开后才显示它的参数字段，不需要编辑任何 JSON。

| 渠道 | 必填参数 | 限制 / 备注 |
|---|---|---|
| 邮件（推荐） | SMTP 服务器、端口、邮箱账号、授权码、收件人 | SSL 用 465，STARTTLS 用 587；授权码自动掩码，不是登录密码 |
| Webhook | 地址 | 可对接企业微信/钉钉/飞书机器人或任意接收 POST JSON 的服务；签名密钥可选 |
| 平台会话 | 目标平台 + UMO（或用 `/wd_bind` 绑定） | v4.30.5 的 `qq_official` **不支持主动消息**，优先选 `webchat` |

`channel_order` 决定按序降级的顺序（同名自动去重）；`dispatch_mode` 可选 `sequential`（首个成功即停，推荐）/ `parallel`（并行广播）；`channel_retries` 控制单渠道失败重试次数。

**渠道启用但必填参数缺失**时发送会自动跳过并记 WARNING，`/wd_status` 显示 `⚠️配置不全:...`，`/wd_test` 会直接列出缺失项。全渠道失败时告警落盘到 `state.json` 的未送达队列，不会丢事件。

### 三步配好邮件

1. 打开 `① 邮件渠道：启用开关` → 下方自动展开邮件参数。
2. 填 `smtp.qq.com`（QQ）/ `smtp.163.com`（163）、端口 465 + 开 SSL（或 587 + 关 SSL 走 STARTTLS）、邮箱账号、**授权码**（网页端生成，不是登录密码）、收件人（多个用英文逗号分隔）。
3. 保存并关闭 → `/wd_test email` 验证真实送达，留意**垃圾邮件箱**。

### UMO 与会话绑定

平台会话渠道用 `/wd_bind webchat` 把当前会话的 UMO 记下来。官方 `send-message.html` 提醒：群消息的 `session_id` 会随隔离对话（`unique_session`）开关改变格式，所以绑定时会记录一份开关快照；之后开关变化，发送前会记 WARNING 提示重新 `/wd_bind`。长期绑定优先用私聊会话，**不要把裸群号当发送目标**。

---

## 配置

WebUI → 插件管理 → QQ 看门狗 → 插件配置。

### 渠道开关与参数

| 配置 | 默认 | 说明 |
|---|---|---|
| `email_enable` / `email_smtp_host` / `email_smtp_port` | 关 / 空 / 465 | 邮件开关、服务器、端口 |
| `email_use_ssl` | `true` | 开 = SSL(465)；关 = STARTTLS(587)，端口要对应 |
| `email_username` / `email_password` / `email_sender` / `email_recipients` | 空 | 账号、授权码（掩码）、发件人（留空同账号）、收件人 |
| `webhook_enable` / `webhook_url` / `webhook_secret` | 关 / 空 / 空 | Webhook 开关、地址、签名密钥 |
| `platform_enable` / `platform_channel` / `platform_umo` | 关 / `webchat` / 空 | 平台会话开关、目标平台、会话标识 |
| `channel_order` | `["email","webhook","platform"]` | 按序降级顺序 |
| `dispatch_mode` / `channel_retries` | `sequential` / 2 | 分发策略、单渠道重试次数 |

### 监控与判定

| 配置 | 默认 | 说明 |
|---|---|---|
| `enabled` | `true` | 后台监控总开关，也可用 `/wd_on` `/wd_off` |
| `watch_target` | `aiocqhttp` | 适配器类型名或平台实例 ID；填错会导致误判下线，用 `/wd_probe` 核对解析值 |
| `probe_interval` / `probe_timeout` | 30 / 5 | 探活周期、单次超时（秒） |
| `offline_threshold` / `online_threshold` | 3 / 2 | 判掉线 / 判恢复的连续次数 |
| `alert_cooldown` / `heartbeat_timeout` | 600 / 120 | 告警冷却、心跳兜底超时（秒） |
| `http_status_url` | 空 | 协议端 HTTP `/get_status` 地址，可选 |

### 告警与高级

| 配置 | 默认 | 说明 |
|---|---|---|
| `quiet_hours` / `quiet_urgent_exception` | 空 / `true` | 静默时段；掉线告警是否作为紧急例外 |
| `alert_template` / `recover_template` | 内置模板 | 占位符 `{event} {target} {time} {reason} {failures} {action}` |
| `admins_only` | `true` | 命令仅管理员可用 |

> `_conf_schema.json` 除官方通用字段外还用了 `condition`、`placeholder`、顶层 `min`/`max`、普通项 `collapsed`，这些已用 v4.30.5 WebUI 源码核实支持，但官方文档未列，跨版本升级时需复核。

---

## 安全建议

1. **别把 `admins_only` 关掉**，除非你确定群里没有乐子人——`/wd_off` 可以直接停掉监控。
2. 邮件授权码在 WebUI 掩码显示，但**明文保存在框架配置文件** `data/config/astrbot_plugin_qq_watchdog_config.json`；提交仓库或截图前先检查。
3. **不要把 `qq_official` 当唯一告警渠道**：已核实 v4.30.5 的 `context.send_message` 不支持该平台的主动消息，会返回失败并触发降级。至少配一个邮件或 Webhook。
4. 收件人先填自己的邮箱测试，再扩散；告警模板里不要贴敏感信息。
5. 全渠道失败会落盘未送达告警，定期检查 `state.json` 的 `undelivered` 队列。

---

## 数据文件

```
data/plugin_data/astrbot_plugin_qq_watchdog/
└── state.json      # 状态机快照、最近 100 条事件、未送达告警、旧版 UMO 绑定
```

会话绑定等小型键值优先走**官方 KV 存储**（`Star` 继承的 `PluginKVStoreMixin`，key `watchdog.bindings`），首次启动会把旧 `state.json` 里的绑定自动迁移过去，不需要手工操作。数据存储始终位于 `StarTools.get_data_dir(self.name)` 返回的插件数据目录，**不写插件自身目录**，升级/重装不会覆盖。

删掉 `state.json` 等于「忘掉历史状态」，不影响监控继续运行。

---

## 自测

```
cd astrbot_plugin_qq_watchdog
python -m pytest tests/ -q     # 43 passed
python -m ruff check .
python -m ruff format --check .
```

单测覆盖状态机防抖/冷却/恢复/静默、分发降级/重试/去重、配置兼容层、平台实例 ID 解析、官方 KV 绑定与 `unique_session` 检测、i18n/metadata/logo 合规。`main.py` 依赖 astrbot 环境，靠「在真实 AstrBot 里加载一次」验证；zip 另用框架 `_PluginUpdater.inspect_plugin_archive` 等做安装包校验。

---

## 常见问题

**端在线却一直发掉线邮件** `watch_target` 填的是适配器类型名，但 v4.30.5 多机器人下实例 ID 才是唯一标识。插件会自动把类型名解析到该类型第一个实例；用 `/wd_probe` 看输出里的「被监控端」是不是实际实例 ID，也可以直接填 WebUI 机器人页里的实例 ID。

**`SMTPSenderRefused: 502 ...`** 一般是 `email_sender` / `email_username` 填成了没有 `@` 的非法地址，或授权码不对。`MAIL FROM` 地址来自发件人/账号，按「三步配好邮件」重填。

**日志里出现「Webhook 已启用但未填地址」** 开关开了但 `webhook_url` 空。填地址或关掉开关即可；该渠道会被自动跳过，不影响其它渠道。

**告警被抑制** 冷却期（默认 10min）、静默时段或 `/wd_mute` 生效时会记录事件但不重复发送，日志里能看到「告警被抑制」。`/wd_status` 会显示静默截止时间。

**从旧版升级后配置丢了** 旧版把渠道塞在嵌套 `channels` 里；AstrBot 在插件实例化前会按新 schema 规范化配置并**删掉 schema 外的 `channels` 键**。因此升级前需把旧值迁移到扁平字段，全新安装无此问题。

**WebUI 里配置项文案不随语言切换** 1.2.0 已补 `.astrbot-plugin/i18n/{zh-CN,en-US}.json`，WebUI 切到英文会显示英文配置文案。

---

## 官方规范对齐（1.2.0）

按 [AstrBot 官方文档](https://docs.astrbot.app/dev/star/plugin-new.html)逐条对齐：持久化只用 `data/plugin_data/<plugin_name>/` 与官方 KV，网络请求全异步（不用 `requests`），提交前跑 ruff，配置项支持官方 i18n，插件专属 logger，`support_platforms` 使用官方适配器 ID，`version` 为不带 `v` 前缀的语义化版本。详见交付说明的合规整改章节。

---

## 灵感来源与许可

- 结构遵循 [AstrBot 插件开发指南](https://docs.astrbot.app/dev/star/plugin-new.html)与官方 helloworld 模板（脚手架保留其 `LICENSE` / `.gitignore`）。
- 渠道抽象参考常见的 Notifier 接口设计，无外部项目代码直接复制。
- 本项目源码沿用脚手架的 **AGPL-3.0** 许可（见 `LICENSE`）。
