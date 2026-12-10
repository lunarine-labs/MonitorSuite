# MonitorSuite Community v1.0.0-beta.4

Beta 4 修复空配置下的 Windows 抖音后台待机、看门狗路径兼容和本地通知参数传递，补强本机 API、Twitch 和 Robin Relay，并完善安装与扫码体验。Windows 包使用独立文件清单和构建暂存目录，并在生成后核对 ZIP 内容及 SHA-256。

本版保留两个 Dashboard、基于本地监控历史的年度回响、B 站动态与直播、抖音录制、Twitch、Hub、Robin 接入及 Edge 扩展。包含 Beta 2 的抖音首次启动修复，以及当前主线的依赖与代码质量修复。Robin Relay 自建部署源码随仓库提供。

升级自建 Robin Relay 时，先在 `services/robin-relay` 执行 `npm run db:remote`，将 `0004_event_broadcast.sql` 应用到远端 D1，再部署新版 Worker。

首次安装与旧版迁移参见 [Windows 使用说明](docs/windows.md)。旧版迁移前请停止旧实例并备份配置、历史和录像，使用新的目录解压。

游戏新闻依赖外部服务，上游不可用时页面可能暂时无法显示新闻。真实账号通知、真实平台直播及自建公网 Relay 需要按自己的环境验收。下载后可用随发行提供的 `SHA256SUMS.txt` 核对 ZIP。

Hub 当前仅建议本机使用。公网多租户部署尚未完成安全验收。
