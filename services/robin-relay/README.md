# Robin Relay

Robin 手机强提醒器的 Cloudflare 消息中转服务。

升级自建 Robin Relay 时，先在 `services/robin-relay` 执行 `npm run db:remote`，将 `0004_event_broadcast.sql` 应用到远端 D1，再部署新版 Worker。

## 当前接口

- `GET /health`：服务健康状态。
- `POST /v1/events`：监控脚本写入事件，需要 `INGEST_TOKEN`。
- `GET /v1/events`：手机读取历史或未读事件，需要 `APP_TOKEN`。
- `GET /v1/stream`：手机 WebSocket 实时连接，需要 `APP_TOKEN`。
- `POST /v1/events/:id/ack`：手机确认已收到。
- `POST /v1/notifications/acknowledge-through`：网页确认携带原操作的 UTC 时间上界 `through`，只处理云端当时已经接收的未读事件。每次最多处理 20 条，仍有待处理项时，代理用同一个时间继续。手机广播沿用单事件 ID。

消息会先写入 D1，再推送到在线手机。手机离线时不会丢失，可通过历史接口补取。

## 已接入端

- `apps/bili-live`：开播、重新开播及关键异常。
- `apps/bili-dynamic`：新动态及鉴权异常。
- `apps/douyin-recorder`：开播及关键录制异常。
- `robin-alert-android`：WebSocket 实时接收、未读补取和“已收到”回执。

飞书仍然独立发送，Relay 失败不会改变监控状态或阻断飞书。

## 安全边界

密钥只通过 Cloudflare Secrets 保存，不写入 Git、代码或配置文件。首版默认单用户 `owner`，数据结构保留后续多用户扩展空间。

本机恢复副本使用当前 Windows 用户的 DPAPI 加密，位于被 Git 忽略的 `.secrets` 目录。Android 0.4.17 起不再把个人令牌编进安装包；在 App「配置 Robin 中转站」中输入自己的私有地址和 App Token。此方式仍接入原有单用户中转，不是公开多账号服务。离线/恢复事件与设备状态同一 D1 事务提交；广播失败时未读接口仍可补取。手机端会保留待发确认，并按活动事件 ID 对账，重复确认不重复广播。

中国大陆 DNS 可能错误解析 `workers.dev`。当前电脑通过本机 SOCKS 代理强制远端解析；手机需要让该域名经过 VPN。拥有正式域名后，应将 Worker 绑定到自有域名以获得更稳定的访问。
