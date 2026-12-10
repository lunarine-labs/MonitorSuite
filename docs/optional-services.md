# 可选服务与自定义素材

## Twitch

在 `apps/twitch-live/config.json` 填写 Twitch 应用凭据和频道，设置 `enabled` 为 `true`。保存后，重新运行 Start-MonitorSuite.cmd。默认在 `apps/twitch-live/recordings` 保存录像，Streamlink 由 Twitch 模块的 Python 环境提供。需要在网页显示其状态时，设置 `dashboard/runtime/monitor-sources.json` 中 Twitch 的 `hidden` 为 `false`，然后停止并启动套件。

## Hub

复制 `dashboard/.env.example` 为同目录的 `.env`，填入自己的随机密钥和管理员注册配置。通过 Start-MonitorSuite.cmd 按需启动 Hub，在网页打开 `/hub`。测试本机 HTTP 时根据模板启用本地 Cookie 选项。通过公网运行需要 HTTPS、生产密钥和自己的部署环境。

## 自建 Robin Relay

使用 [Relay 模块](https://github.com/lunarine-labs/MonitorSuite/tree/main/services/robin-relay) 创建自己的 Worker、D1 数据库和设备凭据。在套件根目录的 `var/robin-relay.local.json` 写入 `{"url":"https://你的-relay-域名"}`。用 `apps/bili-live/secure_store.py` 中的 `save_secure_config` 为当前 Windows 用户生成 `services/robin-relay/.secrets/relay-secrets.dpapi.json`，键为 `INGEST_TOKEN`。用密码输入读取凭据可避免它出现在命令行历史。配置后停止并启动套件。默认本地控制代理仍处理网页暂停和恢复，云端流量只有在同时配置 URL 和凭据后启用。Community 源码仓库包含 Relay 自建部署源码。Windows ZIP 提供 PC 端接入功能。手机端安装包需由用户另行取得。

## 素材

可在 `dashboard/private-assets` 放置有权使用的 `background-music.flac`，或放置 `robin-pet-avatar.png`、`robin-pet-celestial.png` 以及 `robin-pet-stretch.png`、`robin-pet-scan.png`、`robin-pet-live.png`、`robin-pet-sleep.png`、`robin-pet-night.png`。文件存在时优先使用。未配置时，使用随包附带的背景音和 Robin 线稿。素材仍通过本机或 Hub 受权限控制的原有入口提供。

## 默认联网

Dashboard 的电影彩蛋会访问豆瓣即将上映页面。游戏新闻默认读取 B 站「绝区零」官方账号，上游拒绝请求时可能只显示现有缓存。
