# 监控应用

每个子目录是可独立运行、独立健康检查的业务应用。网页不是它们的父进程，关闭网页不会停止监控。

| 应用 | 作用 | 当前入口说明 |
| --- | --- | --- |
| `bili-dynamic` | B站动态采集、去重、可靠投递 | [`bili-dynamic/README.md`](bili-dynamic/README.md) |
| `bili-live` | B站开播检测、录制与会话恢复 | [`bili-live/配置指南.md`](bili-live/配置指南.md) |
| `douyin-recorder` | 抖音直播检测、录制和打包 | [`douyin-recorder/MONITORSUITE.md`](douyin-recorder/MONITORSUITE.md) |
| `twitch-live` | 预留 Twitch 监控，页面当前隐藏 | [`twitch-live/README.md`](twitch-live/README.md) |

计划任务名称、配置与健康路径不在这里复制，统一读取 `dashboard/runtime/monitor-sources.json`。
