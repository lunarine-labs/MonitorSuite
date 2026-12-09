# B站动态监控 → 飞书推送

监听指定 B 站 UP 主的空间动态，新动态自动推送到飞书群聊。支持 AI 内容判定、关键词过滤、静默时段、Cookie 失效告警和看门狗守护。

## 功能特性

- **可靠投递**：SQLite outbox 先持久化、飞书确认成功后再完成投递；失败自动指数退避重试。
- **增量去重**：`data/seen.json` 只记录已终结或已进入可靠队列的动态。
- **AI 内容判定**：接入智谱 GLM，把动态分为 `urgent` / `normal` / `skip` 三档。
- **UP 等级**：
  - `L1` 核心 UP：全部推送，不走 AI。
  - `L2` 关注 UP：走 AI 判定，按结果分别处理。
  - `L3` 跟踪 UP：只推 `urgent`，其余跳过。
  - AI未配置、调用失败或无法判定时，L3降级普通投递并记录WARN，不把消息当成已过滤。
- **关键词过滤**：支持 `any` / `all` / `regex` 三种模式 + `exclude` 黑名单。
- **推送聚合**：同一 UP 多条新动态合并为一条消息，避免刷屏。
- **静默时段**：支持 `hold`（累积后补推）或 `skip`（直接丢弃）。
- **Cookie 失效告警**：连续鉴权失败自动飞书提醒。
- **看门狗守护**：进程崩溃或卡死时自动重启。
- **WBI 签名**：自动计算 B 站接口所需的 `w_rid` / `wts` 签名。

## 环境要求

- Windows 发行版使用 Python 3.12，并为本模块建立独立的 `.runtime`。

当前运行时已随项目部署在内部盘。更新依赖：

```bash
.runtime\Scripts\python -m pip install -r requirements.txt -r requirements-dev.txt
```

运行时依赖固定在 `requirements.txt`，测试依赖单独放在 `requirements-dev.txt`。

## 配置文件

`max_age_days` 默认7（0表示不限制），仅用于日常防旧消息刷屏，不把年龄过滤的ID记为已处理。显式 `--backfill N` 不受年龄限制；以前已进入seen的旧记录需要搭配 `--force-backfill`。不改变原来的检测间隔。

健康文件按UID保留本轮结果、最后成功时间和连续失败次数。任一目标失败会在网页WARN；持续失败或通知积压超过阈值由看门狗告警（含独立Robin队列），不因此重启健康进程。

2026-11-29：动态采用匿名优先、Cookie兜底。匿名使用独立访客会话和白名单缓存，不携带账号Cookie；每页最多尝试一次。匿名失败、结构异常或返回空列表时，才以登录态完整复核一次抓取流程（保留原重试上限），不混合两种身份的分页。没有Cookie且匿名返回空列表时标记“待确认”，不把未知结果当成功。访客身份通常缓存6小时，有票据时最长24小时，初始化失败退避5分钟；不启动浏览器、不轮换IP，不修改原600秒检测节奏、seen和推送逻辑。

健康JSON的每个UID记录 `fetch_mode`（`anonymous` / `cookie_fallback` / `cookie_failed`）、匿名失败类型和条数；日志也记录实际路径。公开接口不保证包含仅登录/特定权限可见内容，匿名非空也不是内容完整性的证明。nav登录校验独立于12小时WBI签名缓存，仅在使用Cookie兜底、凭据变化或距上次校验超过24小时时执行（有超时、无重试）；匿名正常的其余轮次复用校验结果。明确未登录走已有Cookie提醒（仍受冷却控制），网络或风控只标记“暂不可校验”，不误报过期。`-352` 与412归类风控，不直接视为登录失效。每日自动续期检查仍保留，因此不承诺完全没有账号请求。

若某 UID 匿名空结果或明确风控，但 Cookie 抓取成功，1 小时内该 UID 复用可用路径（`anonymous_cooldown`），不每轮额外探测或校验 nav；Cookie 路径失败则立即重新尝试匿名。加密登录文件读取失败不会阻止启动：没有上次有效登录态时仅匿名抓取，并在健康状态标记备用凭据不可用。

需要更新登录态时，可用 `.runtime\Scripts\python.exe ..\..\tools\login_bilibili_qr.py`：B站App扫码并确认后，验证新登录态，将Cookie和刷新令牌存入直播模块原有的DPAPI文件；动态配置仅保留 `cookies_from_secure_store: true`，原Cookie字段留空。旧配置只做当前Windows账户加密备份。工具不重启监控、不发测试消息；动态在原检测边界热加载，直播在下次取流/FFmpeg起录时读取新Cookie，不改正在运行的FFmpeg。

自动续期只由动态主循环负责：每日检查一次是否需要刷新，服务器未要求时不刷新；失败至少退避15分钟，不加快动态检测。先保存新Cookie/令牌和待确认状态，再确认旧会话失效；重启后待确认只补确认，不重复刷新。明确失效或续期令牌不可用时提示扫码，临时网络异常不冒充登录过期。凭据和待确认令牌都不进入健康JSON/日志。Windows账户或用户配置文件丢失后，仍需重新扫码；此机制不能保证永久免授权。

复制 `config.yaml`（已提供模板），修改以下关键字段：

```yaml
feishu:
  webhook: "https://open.feishu.cn/open-apis/bot/v2/hook/xxxxxxxx-xxxx-xxxx"
  secret: ""  # 若启用签名校验则填写

cookies:
  SESSDATA: "your_sessdata_here"

watch_list:
  - mid: "25470223"
    name: "示例UP主"
    level: L2
    keywords: []
    exclude: []
```

> 敏感信息建议使用环境变量，如 `${BILI_SESSDATA:}`、`${BILI_FEISHU_WEBHOOK:}`。

## 使用方式

### 常驻监控（推荐）

```bash
python bili_dynamic_watch.py
```

### 单次检测

```bash
python bili_dynamic_watch.py --once
```

### 仅初始化（记录当前最新动态，不推送）

```bash
python bili_dynamic_watch.py --init
```

### 回溯推送最近 N 条历史

```bash
python bili_dynamic_watch.py --once --backfill 5
```

### 干跑（检测但不推送）

```bash
python bili_dynamic_watch.py --once --dry-run
```

干跑不会发送旧待投递消息，也不会修改 `seen.json`、投递库、AI 缓存或反馈文件。

### 幂等回溯与强制回溯

默认回溯不会重复发送已经处理过的动态：

```bash
python bili_dynamic_watch.py --once --backfill 5
```

明确需要重发时：

```bash
python bili_dynamic_watch.py --once --backfill 5 --force-backfill
```

### 测试飞书 webhook

```bash
python bili_dynamic_watch.py --test-push
```

### 校验配置

```bash
python bili_dynamic_watch.py --validate-config
```

## 看门狗

`watchdog.py` 会监控主进程心跳，崩溃或卡死时自动重启并告警：

```bash
.runtime\Scripts\python watchdog.py
```

它同时读取 `data/health.json`，检查最后成功抓取时间和连续全量失败次数。TLS、Cookie、网络等导致“进程活着但一条也抓不到”的故障也会触发处理。

Windows 后台启动：

```bat
start_dynamic_watch.bat
start_dynamic_watch.bat --watchdog
```

## 状态文件

- `data/delivery.db`：可靠投递 outbox，包含待发送、重试和已确认记录。
- `data/seen.json`：有界增量索引；不是唯一投递依据。
- `data/health.json`：业务健康状态。
- `data/pending.json`：旧版静默队列；启动后会一次性迁移到 SQLite。
- `data/ai_cache.json`：按提示词版本和模型隔离的 AI 缓存。

## 运行测试

```bash
.runtime\Scripts\python -m pytest tests/ -v
```

## 常见问题

**Q: 返回 -101？**
A: 登录态已失效，更新 `cookies.SESSDATA`。

**Q: 返回 HTTP/API 412？**
A: 这是 B 站风控，不直接等同于 Cookie 过期。检查请求频率、出口 IP、UA、buvid3 与登录态；脚本会把它计入业务抓取失败，由看门狗统一告警。

**Q: 飞书收不到消息？**
A: 先跑 `--test-push`，确认 webhook 地址和 IP 白名单/签名校验配置正确。

**Q: 消息刷屏？**
A: 把 `push.mode` 设为 `aggregate`，或给 UP 主配置 `keywords` / `exclude`。

**Q: AI 判定不准？**
A: 查看 `data/ai_decisions.tsv`，在最后一列标注 `y`/`n` 后调优提示词。
