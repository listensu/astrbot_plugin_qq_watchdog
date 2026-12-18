# astrbot-plugin-qq-watchdog（QQ 看门狗）

面向运维场景的**平台健康监控与故障告警**插件。默认监控 QQ（OneBot v11 / `aiocqhttp`）平台端的在线状态；确认掉线后，按配置的优先级与策略，通过邮件 / 平台会话 / Webhook 等至少一条可用渠道把告警送达管理员，恢复后再发通知。

> 当前版本：1.2.0。需求与验收标准见 `../docs/`。

## 核心功能

| 模块 | 文件 | 说明 |
|---|---|---|
| 状态机 | `state_machine.py` | `ONLINE→SUSPECT→OFFLINE→RECOVERING→ONLINE`，连续失败/成功阈值防抖、告警冷却、静默 |
| 探活 | `probe.py` | 三种方式降级：平台实例 `get_status` → HTTP `/get_status` → 消息心跳兜底；全部异步带超时 |
| 通知渠道 | `notifiers/` | 统一 `async send(title, text) -> bool`；A 类走 `context.send_message`，B 类邮件/Webhook 直连 |
| 分发器 | `dispatcher.py` | 按序降级 / 并行广播、单渠道重试、事件去重、全失败落盘 |
| 持久化 | `store.py` | 状态、最近 100 条事件、未送达告警 → `data/plugin_data/astrbot_plugin_qq_watchdog/state.json`；会话绑定走官方 KV 存储（兼容旧 `state.json`） |
| 命令 | `main.py` | `/wd_status` `/wd_probe` `/wd_bind` `/wd_test` `/wd_mute` `/wd_on` `/wd_off` `/wd_help` |
| 配置表单 | `_conf_schema.json` | WebUI 可视化配置，密码字段掩码 |
| 多语言 | `i18n.py` / `.astrbot-plugin/i18n/` | 告警与回复模板（zh-CN / en-US）+ WebUI 配置文案与元数据的官方 i18n 翻译 |

## 判定逻辑（默认值）

- 每 **30s** 探活一次；连续 **3** 次失败 → OFFLINE 并告警（约 90s，满足 ≤2 分钟目标）。
- OFFLINE 后 **10min** 冷却期内不重复告警。
- 恢复需连续 **2** 次成功；恢复通知走同一分发器。
- 静默时段（如 `23:00-07:00`）默认仍允许紧急（下线）告警，可关闭。
- **多机器人实例 ID 自动解析**：v4.30.5 的平台实例 `meta.id` 是配置里的唯一机器人 ID（如「绘梨衣」），`aiocqhttp` 只是适配器类型名（`meta.name`）。`watch_target` 两者都可填，类型名会自动解析到该类型第一个实例；解析结果用于实例探活与消息心跳，避免因 ID 失配造成"端在线却判下线"的误报。

## 配置指南（WebUI → 插件管理 → QQ 看门狗）

配置采用**扁平字段 + 条件显示**，不需要编辑任何 JSON：每个渠道一个启用开关，打开后才会显示它的参数字段，每项都带说明与示例占位。

### 三步配置一个渠道（以邮件为例）

1. **打开开关**：把 `① 邮件渠道：启用开关` 打开 → 下方自动展开邮件参数。
2. **填写参数**（带 `hint` 提示）：
   - `SMTP 服务器`：QQ 邮箱填 `smtp.qq.com`，163 填 `smtp.163.com`。
   - `SMTP 端口` + `使用 SSL`：SSL 用 **465**（开关开），STARTTLS 用 **587**（开关关），两者要对应。
   - `邮箱账号`、`授权码`（自动掩码，非登录密码）、`发件人`（可留空）、`收件人`（多个用英文逗号分隔）。
3. **测试**：保存并关闭 → 发 `/wd_test email` 验证真实送达；重点检查**垃圾邮件箱**。

其它渠道：
- **Webhook**：打开 `② Webhook 启用开关` → 填 `Webhook 地址`（必填）、签名密钥（可选）。
- **平台会话**：打开 `③ 平台会话启用开关` → 选目标平台（webchat / qq_official）→ UMO 可留空，用 `/wd_bind` 在会话里绑定。

### 分发与优先级
- `channel_order`：按序降级的顺序，选 `email` / `webhook` / `platform`，同名自动去重。
- `dispatch_mode`：`sequential`（默认，首个成功即停）/ `parallel`（并行广播）。
- `channel_retries`：单渠道失败重试次数。

### 配置校验与异常处理
- 渠道已启用但**必填参数缺失**（如邮件缺授权码/收件人、Webhook 缺地址）→ 发送时自动跳过该渠道并记录 WARNING，`/wd_status` 会显示 `⚠️配置不全:...` 提示。
- `/wd_test` 无可用渠道时，会直接列出缺失项，便于定位。
- 重复渠道名只构造一次（去重），不会重复发送。
- 所有网络发送均带超时并捕获异常，单个渠道失败不会导致插件崩溃。

### ⚠️ 从旧版升级（嵌套 channels → 扁平字段）
旧版把渠道配置放在名为 `channels` 的 JSON 编辑器里。AstrBot 在加载插件时，会**先按新 schema 规范化配置文件**：补上新字段默认值，并删除 schema 中已不存在的 `channels` 键——这个过程发生在插件代码运行之前。因此：
- **全新安装**：无此问题，直接按上面三步配置即可。
- **已有旧配置升级**：请在**启动 AstrBot 之前**，把旧 `channels.email.*` 等值手工迁移到对应的扁平字段（或重新填写）；一旦启动过一次，旧 `channels` 键会被框架删除，旧值不再可读。

## 命令

| 命令 | 作用 |
|---|---|
| `/wd_status` | 被监控端状态、连续失败/成功数、最近探活/告警、渠道健康度（含配置不全提示） |
| `/wd_probe` | **立即执行一次真实探活**并输出结果（在线/离线、判定方式、耗时、原因、当前状态、被监控端实际实例、渠道健康）；纯诊断，不改变监控状态、不触发告警，也可用来核对 `watch_target` 的解析结果 |
| `/wd_bind <渠道>` | 把当前会话绑定为平台渠道（qq_official / webchat）的告警目标 |
| `/wd_test [渠道]` | 向指定或全部启用渠道发测试告警；渠道名支持 `email`/`mail`/`webhook`/`platform` 及中文别名 |
| `/wd_mute <分钟>` | 临时静默 N 分钟（0 取消） |
| `/wd_on` / `/wd_off` | 快速启用 / 停用监控 |
| `/wd_help` | 命令帮助 |

默认仅管理员可用（`admins_only=true`）。

## 接入方式

1. 将本目录（`astrbot_plugin_qq_watchdog/`）整体复制到 AstrBot 的 `data/plugins/` 下。
2. 确保 `requirements.txt` 中的 `aiosmtplib` 已安装（AstrBot 环境内执行 `uv pip install aiosmtplib` 或由插件管理器处理）。
3. 重启 / 重载插件 → `initialize()` 启动后台任务。
4. 在 WebUI 配置渠道并 `/wd_bind`、`/wd_test` 验证。

## 重点验证的测试点

- **AC1 下线告警**：停止协议端 → 连续 3 次失败 → ≤2 分钟内收到含时间/原因的告警（邮件最容易验证）。
- **AC2 防抖**：人为制造 1 次探活失败（如短暂断开）→ 不告警。
- **AC3 渠道降级**：禁用/填错高优先级渠道 → 自动尝试下一渠道；邮件成功即视为送达。
- **AC4 恢复通知**：恢复协议端 → 连续 2 次成功 → 收到恢复通知，计数/冷却重置。
- **AC5 手动验证**：`/wd_test email`、`/wd_probe`、`/wd_status` 正常。
- **AC6 配置生效**：WebUI 改 `probe_interval` 并重载 → 下次探活按新周期。
- **AC7 健壮性**：SMTP 密码填错 → 插件不崩溃、记录 ERROR、降级下一渠道。
- **AC8 持久化**：重载插件 → 状态与 UMO 绑定不丢失。
- **⚠️ qq_official 限制**：已核实 AstrBot v4.30.5 的 `context.send_message` **不支持 qq_official 主动消息**。该渠道大概率发送失败并触发降级，请勿把它作为唯一告警渠道；优先用邮件或 Webhook。
- **UMO 稳定性**：开启隔离会话（`unique_session`）时群会话 UMO 会变化，长期绑定优先私聊会话。`/wd_bind` 会记录绑定时的开关快照；若之后该开关变化，发送前会记 WARNING 提示在目标会话重新执行 `/wd_bind`（官方 `send-message.html` 的警告）。

## 官方规范对齐说明

- **存储**：状态/事件/告警落 `StarTools.get_data_dir(self.name)` 返回的 `data/plugin_data/<plugin_name>/`；会话绑定等小型键值用官方 KV 存储（`Star` 继承的 `PluginKVStoreMixin`）；不写插件自身目录，不依赖任何本地目录回退。
- **配置表单字段**：`_conf_schema.json` 除官方通用字段外还使用了 `condition`、`placeholder`、顶层 `min`/`max`、普通项 `collapsed` 等字段。这些已用 AstrBot v4.30.5 WebUI 源码（`AstrBotConfigV4.vue` / `ConfigItemRenderer.vue`）核实支持，但官方文档未列，属实现细节依赖；跨版本升级时需复核。
- **日志与语言**：使用框架注入的 `self.logger`（插件专属 logger）；语言查询按官方 i18n 规范传入 UMO。

## 运行测试

```bash
cd astrbot_plugin_qq_watchdog
python -m pytest tests/ -q
# 或
python -m unittest discover -s tests -v
```

## 灵感来源与许可

- 插件开发遵循 [AstrBot 插件开发指南](https://docs.astrbot.app/dev/star/plugin-new.html) 与官方 helloworld 模板（脚手架保留其 LICENSE / `.gitignore`）。
- 渠道抽象参考了常见的 Notifier 接口设计（`async send(title, text) -> bool`），无外部项目代码直接复制。
- 本项目源码沿用脚手架的 AGPL-3.0 许可（见 `LICENSE`）。
