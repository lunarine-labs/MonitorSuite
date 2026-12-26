> 公网多租户部署尚未完成安全验收，当前仅建议本机使用。

# LocalMonitorCenter

一个只在本机运行的统一监控与受控配置中心。它整合了原来的三套监控面板思路，但不接管、注册、启用或改写现有 Windows 计划任务。

## 本机启动

Windows 版在项目根目录双击 `Start-MonitorSuite.cmd`。启动成功后打开 [本机监控中心](http://127.0.0.1:13000/)。首次安装、正常停止和升级见 [Windows 使用说明](../docs/windows.md)。

从源码开发时，在 `dashboard` 目录使用 Node.js 24 和 `npm ci`。执行 `npm test` 构建并测试本机面板，`npm run typecheck` 检查类型。独立的 Dashboard 工具链最低需要 Node.js 22.19，Windows 安装程序要求 Node.js 24 或兼容的更高版本。

- `npm run build` 为 Windows 的 Node.js 服务生成 `dist/client` 和 `dist/server`。
- `npm run build:worker` 只为可选的 Cloudflare 环境生成 `.cloudflare/output`，不执行部署。
- `npm run center` 只启动本机面板服务。已有 Community 任务占用端口时请使用已启动的页面。

## 页面包含什么

年度报告新版预览：`/annual-story`（可带 `?year=2026`）。自然滚动的年度刊物设计，读取现有年度 API；旧报告内有“新版预览”入口，经典、倒带等原版本保持不变。当前是隔离的视觉候选，不修改统计口径或监控逻辑。

- 三套服务的进程、PID、心跳年龄、业务指标和看门狗真实性复核。
- 页面在线时约 2 秒一次轻量读取，无页面连接时降为约 10 秒；独立深度复核默认约 120 秒，也可在页面手动触发。
- 轻量检查逐目标/逐房间识别失败与通知积压，不用其它目标成功掩盖异常。120秒仅是计划任务深检，不是直播检测间隔。
- Hub轮询按用户有界并发、单用户保留节奏；轮次有时间预算并轮换目标，慢用户不串行阻塞全部用户。目标状态和通知待发记录在同一事务提交，各渠道独立持久化重试；新增动态目标必须先配置Cookie，旧目标配置不足会暴露poll_error。Hub未启用时不因部署补丁自动启用。
- B站动态 UID、B站直播间号、抖音直播地址的添加和移除。
- B站/抖音直播间的添加和编辑面板可单独关闭网页通知音乐、选择本地音频和试听；仍保留通知显示。此项独立立即保存到当前浏览器（音频存IndexedDB，不上传），不影响飞书/手机、背景音乐或监控配置；清理站点数据会重置，不自动同步其他浏览器。普通浏览器仍需先点击解锁音频。
- 配置写入前预览、第二次确认、版本冲突检查、自动备份和原子替换。
- 仅在确实缺少进程或看门狗时开放的修复按钮。
- 固定指向活动 `_MonitorSuiteCommunity` 计划任务的受控重启按钮。
- 配置备份回滚，以及文件路径和计划任务注册状态诊断。

## 真实性来源

| 页面服务 | 快速来源 | 深度复核 | 活动任务 |
| --- | --- | --- | --- |
| B站动态 | `apps\bili-dynamic\data\heartbeat.txt`、`health.json`、PID 锁 | 进程命令行、业务健康、看门狗 | `BiliDynamicWatch_MonitorSuiteCommunity` / `BiliDynamicWatchdog_MonitorSuiteCommunity` |
| B站直播间 | `%APPDATA%\monitorsuite_community_bili_live\heartbeat.json` | 进程命令行、直播状态、看门狗 | `BiliLiveMonitor_MonitorSuiteCommunity` / `BiliLiveMonitor_Watchdog_MonitorSuiteCommunity` |
| 抖音直播 | `DouyinLiveRecorder\logs\dlr_health.json` | 进程命令行、业务心跳、磁盘、看门狗 | `DouyinLiveRecorder_MonitorSuiteCommunity` / `DouyinLiveRecorder_Watchdog_MonitorSuiteCommunity` |

页面显示的快速读取耗时是真实文件读取耗时，不把约 7–10 秒的 Windows 深度进程扫描伪装成实时结果。深度结果会带自己的完成时间和耗时。

## 写入与修复安全边界

配置操作的顺序固定为：

```text
预览变更 -> 用户第二次确认 -> 复核原文件哈希 -> 创建备份 -> 原子写入
```

- 浏览器不能提交文件路径、计划任务名或任意命令。
- API 只监听 `127.0.0.1:19527`，并只接受本机页面来源。
- B站两套配置修改后只提示需要重启，不会自动打断当前进程。
- 修复只会尝试拉起缺失的活动主任务和看门狗；网络或鉴权告警不会靠重启掩盖。
- 受控重启会中断对应活动主任务，所以必须经过第二次确认。
- 旧任务 `BiliDynamicWatch`、`BiliDynamicWatchdog`、`BiliLiveMonitor_Watchdog` 不在网页白名单中，保持禁用。
- Cookie、Webhook、密钥等字段不会通过 API 返回到页面。

## 备份

整合前的三个原面板文件保存在：

```text
var\backups\20260718-152521-existing-panel
```

以后由网页产生的配置备份保存在：

```text
var\backups\config
```

`var` 已加入 `.gitignore`。其中的原配置可能包含敏感值，应当只留在本机，不要上传或发送。

## 目录结构

```text
LocalMonitorCenter/
├─ app/                       网页组件、样式和元数据
├─ public/                    页面分享图
├─ runtime/                   本机 API、快速检查、配置管理和深度检查脚本
├─ scripts/                   启动与验证脚本
├─ tests/                     隔离的配置、回滚、修复和渲染测试
├─ var/                       本机备份与审计日志（不进版本库）
├─ start-monitor-center.bat   明显的一键入口
└─ README.md                  本说明
```

`build/`、`worker/`、`.openai/` 和 `vite.config.ts` 是网页构建运行时需要的文件；业务代码都集中在上面列出的 `app`、`runtime` 和 `scripts` 中。

## 验证命令

```powershell
npm test
powershell.exe -NoProfile -ExecutionPolicy Bypass -File runtime\check_monitors.ps1 -ValidateFixPaths
powershell.exe -NoProfile -ExecutionPolicy Bypass -File runtime\check_monitors.ps1 -Json -NoPause
```

`npm test` 使用临时目录和模拟计划任务验证实际写入、备份、回滚、修复及重启 API，不会碰真实配置或真实任务。

只验证 runtime 源码时，可直接运行 `npm run test:quick -- tests/runtime-api.test.mjs tests/fast-checker.test.mjs`。页面和正式产物改动仍用 `npm test` 先重新构建再验收。

## 单独启动

开发模式需要两个终端：

```powershell
npm run runtime
npm run dev
```

正式构建：

```powershell
npm run build
powershell.exe -NoProfile -ExecutionPolicy Bypass -File scripts\start-center.ps1 -Mode production
```

## MonitorHub 多租户订阅服务（可公开部署）

除了上面"只在本机运行"的管理控制台，本项目还提供一个**可公开部署的多租户订阅服务** `runtime/hub-server.mjs`，与本地 `monitor-server.mjs` **物理分离**：用户用邮箱密码登录，各自上传自己的 B 站 Cookie、添加要盯的主播（开播 / 动态）、配置属于自己的通知渠道（ntfy / Webhook / 飞书 / Twilio）。检测在服务器侧多租户轮询，命中开播或新动态时向对应用户的渠道推送。

### 安全边界（务必遵守）

- `monitor-server.mjs`（含改配置、`schtasks` 重启等**特权接口**）**只绑定 `127.0.0.1`，绝不对公网暴露**。公网只暴露 `hub-server.mjs` 的用户接口。
- 敏感字段（Cookie、飞书 / Twilio 凭据）以 **AES-256-GCM 加密**存储；主密钥来自环境变量 `HUB_SECRET`，与数据库分开保管。
- 所有用户接口按会话强隔离，各人只见各人的数据；注册 / 登录接口按 IP 限流。

### 环境变量

| 变量 | 说明 | 默认 |
| --- | --- | --- |
| `HUB_SECRET` | 加密主密钥（≥16 位强随机），**必填** | 无（未设置会拒绝启动） |
| `HUB_DB` | SQLite 数据库路径 | `var/hub/hub.db` |
| `HUB_HOST` / `HUB_PORT` | 监听地址 / 端口 | `127.0.0.1` / `19530` |
| `HUB_ALLOWED_ORIGIN` | 允许的站点来源（逗号分隔，用于 CORS + 携带 Cookie） | `http://127.0.0.1:13000,http://localhost:13000` |
| `HUB_TRUST_PROXY` | 设为 `1` 表示服务在反代/CDN 之后，按 `X-Forwarded-For` 取真实客户端 IP 做限流 | 关闭（直连取 socket IP） |
| `HUB_POLL_MS` | 轮询间隔毫秒 | `60000` |
| `HUB_ENABLE_POLLER` | 设为 `0` 可只跑 API 不跑轮询 | 开启 |
| `HUB_INSECURE_COOKIES` | 设为 `1` 关闭 Cookie 的 `Secure`（仅本地 http 调试用） | 关闭（默认 Secure） |
| `NEXT_PUBLIC_HUB_API` | 前端 `/hub` 页面调用的 hub API 地址（如 `https://api.example.hk`） | 本地回落 `http://<host>:19530` |
| `HUB_MAX_TARGETS` / `HUB_MAX_CHANNELS` | 单账号订阅目标 / 通知渠道数量上限（防滥用与风控） | `30` / `10` |
| `HUB_ADMIN_EMAIL` | 后台管理员邮箱，多个邮箱用逗号分隔；管理员注册可跳过邀请码 | 无 |
| `HUB_INVITE_REQUIRED` | `1` 仅允许邀请码注册，`0` 开放注册但仍接受高级邀请码 | `1` |
| `HUB_TURNSTILE_SECRET` | Cloudflare Turnstile 服务端密钥；设置后注册强制人机验证，不设则跳过 | 未设置（跳过） |
| `NEXT_PUBLIC_TURNSTILE_SITEKEY` | 前端 Turnstile 站点公钥；设置后注册页渲染验证控件 | 未设置 |
| `HUB_LOG` | 运行日志文件路径 | `var/hub/hub.log` |

### 香港服务器部署

```powershell
$env:HUB_SECRET = "<你的强随机主密钥>"
$env:HUB_ADMIN_EMAIL = "<你的管理员邮箱>"
$env:HUB_INVITE_REQUIRED = "1"
node runtime/hub-server.mjs
```

用 Caddy / Nginx 在前面终止 HTTPS，把公网域名反代到 `127.0.0.1:19530`；前端构建时设置 `NEXT_PUBLIC_HUB_API` 指向该 HTTPS 域名。公开访问入口为 `/hub`。海外（香港）托管无需 ICP 备案。

**加固要点**：一旦挂在反代/CDN 之后，务必设 `HUB_TRUST_PROXY=1`，否则按 IP 的限流会因所有请求共用反代 IP 而失效。强烈建议再前置一层 Cloudflare（橙云）承接 L3/L4 DDoS 与 WAF——应用层无法抵御洪水式流量攻击。用户填写的 ntfy/Webhook 地址已内置 SSRF 防护：字面私网 IP 在保存时即被拒绝，域名在每次推送前会解析并复核，指向环回/内网/云元数据（如 `169.254.169.254`）的地址一律拦截。

### 本地自建（不想让凭据离开本机）

怕风险的用户可拿源码在自己电脑上跑同一套 hub：设置本机 `HUB_SECRET`、以 `HUB_INSECURE_COOKIES=1` 在 `127.0.0.1:19530` 启动 `hub-server.mjs`，前端 `/hub` 会自动回落到本机地址。此时 Cookie 与凭据只存在你自己机器上。

### 进程守护与已内置的上线加固

- **崩溃自愈**：用 `npm run hub:supervised`（`runtime/hub-supervisor.mjs`）代替直接启动，子进程崩溃会按指数退避自动重启，日志写 `var/hub/supervisor.log`；也可把它挂成 Windows 计划任务开机自启。
- **启动前置检查**：未设置 `HUB_SECRET` 时服务拒绝启动（避免用弱默认密钥）。注意主密钥一旦更换，历史加密的 Cookie/凭据将无法解密，务必固化保存并定期备份 `var/hub/hub.db`。
- **每账号配额**：单账号目标 / 渠道数量受 `HUB_MAX_TARGETS` / `HUB_MAX_CHANNELS` 限制，防止单人滥用拖垮 B 站接口。
- **注册合规**：注册需显式勾选同意服务条款与隐私声明，`consent_at` 落库留痕；可选接入 Turnstile 拦截机器人注册。
- **邀请码分级**：准入邀请码只放行注册；高级邀请码直接授予最高普通用户等级及音乐、Robin 权限，但不会产生管理员权限。邀请码明文只在生成时返回一次，数据库仅保存 SHA-256 摘要，并支持次数、有效期和后台停用。
- **专属资源鉴权**：背景音乐和 Robin 图片不再从公开静态地址提供，只有已登录且获批的用户能通过受保护接口读取。
- **Cookie 健康反馈**：轮询每轮用 nav 接口判定各用户 Cookie 登录态，失效时在 `/hub` 提示重新上传，不再静默失联。
- **会话清理**：过期会话每小时自动清理。

### 仍需你决策后才能补齐的项

- **邮箱验证 / 密码找回**：需要你先选定邮件服务商（SMTP / Resend 等）并提供密钥，届时再接入发信与重置链接。当前 `verified` 字段已预留。
- **DDoS / WAF**：应用层无法抵御洪水式流量，需在香港服务器前置 Cloudflare（橙云）。

开播记录由本地 API 从 B 站逐房间场次和抖音开关播日志同步到 SQLite。两版主页查询北京时间最近一个日历年，较早记录仍可用于年度回响。旧 JSON 和手动补录随首次迁移保留，重复的旧统计按监控场次优先显示。查看或导出旧记录时，原始日志仍可独立核对。
