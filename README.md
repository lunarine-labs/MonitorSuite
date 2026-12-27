# MonitorSuite

简体中文 · [English](README.en.md)

MonitorSuite 是一套在自己电脑上运行的主播动态和直播监控中心。它把 B站动态、B站直播、抖音直播录制、通知和活动历史放在一个页面里，也保留了 Twitch、年度回顾、Hub 订阅、Robin 和 Edge 联动模块。

当前 Windows 预发行版为 `v1.0.0-beta.6`。B站直播开始录制后会检查实际写入，抖音能单独显示异常房间。录制中、封装中或状态不明时，普通重启会被拦下。

本版项目自有内容采用 [MITNC-1.0（No Claude）](LICENSE)。旧版和第三方许可见 [许可证与第三方声明](NOTICE.md)。

[下载 Windows 版（ZIP）](https://github.com/lunarine-labs/MonitorSuite/releases/download/v1.0.0-beta.6/MonitorSuite-Windows-v1.0.0-beta.6.zip) · [SHA-256 校验文件](https://github.com/lunarine-labs/MonitorSuite/releases/download/v1.0.0-beta.6/SHA256SUMS.txt) · [发行说明与验收范围](https://github.com/lunarine-labs/MonitorSuite/releases/tag/v1.0.0-beta.6)

## 界面截图

![MonitorSuite V1 白天模式项目展示](docs/screenshots/project-preview-v1-light.png)

![MonitorSuite V1 白天模式监控状态](docs/screenshots/dashboard-v1-light.png)

[查看添加监控界面](docs/screenshots/add-monitors.png)。展示图使用公开版界面和示例数据。

## Windows 快速开始

1. 将 Windows ZIP **完整解压**到一个长期使用且可写的目录，例如“文档”里的 MonitorSuite。请勿从 ZIP 预览窗口直接运行。
2. 双击 **Start-MonitorSuite.cmd**。脚本会检查 Node.js 24+、Python 3.12 和 FFmpeg（含 ffprobe），使用已有工具或项目内副本。首次联网下载项目依赖，创建空配置后打开浏览器。 [缺少工具时的准备步骤](docs/windows.md)
3. 打开 [监控中心](http://127.0.0.1:13000/)，用「添加监控」录入自己的 B站 UID、直播房间号或抖音直播间链接。需要整场录制时，在对应监控配置中启用录制。B站直播房间配置保存后按页面提示重启该模块。
4. B站公开内容可以先使用匿名访问。遇到登录要求时，双击 **Login-Bilibili.cmd** 并用自己的 B站 App 扫码。飞书和其他可选通知需要填写自己创建的 Webhook 或凭据。

初次启动时监控列表为空，历史和年度回顾会从自己的数据开始累积。网页还有一套已保留的 [v2 界面](http://127.0.0.1:13000/v2)。ZIP 带有已构建的网页，安装时会下载运行依赖。开发者从源码使用同一个安装入口，首次会额外构建网页。

| 文件 | 用途 |
| --- | --- |
| Start-MonitorSuite.cmd | 启动本地网页和后台监控。关闭浏览器后后台继续运行。 |
| Install-MonitorSuite.cmd | 校验或重装依赖，已有用户配置会保留。 |
| Check-Status.cmd | 查看本发行版的 Windows 任务状态。启动日志在 `var/windows/`。 |
| Stop-MonitorSuite.cmd | 停止后台和网页。检测到正在录制或录制状态不明时暂停操作。 |
| Uninstall-MonitorSuite.cmd | 停止并移除发行版注册的任务，以及本安装目录注册的 Edge 桥接。 |

任务以当前 Windows 用户按需启动。重启或退出 Windows 后，重新双击启动即可。仅支持同一台电脑上一套 Community 安装，首次安装后请保留原解压位置。内置网页与管理 API 监听环回地址，端口为 13000 和 19527，Hub 默认用 19530。

卸载后如要腾出磁盘空间，请先备份配置、活动历史和录像，再删除解压目录。B站直播的心跳、历史和默认录像目录位于 `%APPDATA%\monitorsuite_community_bili_live`，请按自己的保留需要处理。用户自行指定的录像目录、Python、Node.js 与 FFmpeg 由用户管理。 [配置录像、通知与日常使用](docs/windows.md)

## 可选组件

- **监控与录制**见 [B站动态](apps/bili-dynamic/README.md)、[B站直播](apps/bili-live/配置指南.md)、[抖音录制器](apps/douyin-recorder/MONITORSUITE.md) 和 [Twitch](apps/twitch-live/README.md)。Twitch 未配置时不启动，配置模板随包提供。
- **网页、年度回顾与 Hub**见 [Dashboard](dashboard/README.md)。Hub 使用独立 SQLite 数据库。启用前在本机复制并填写 `dashboard/.env.example`；公开服务部署请先审查部署配置和网络边界。
- **手机联动和通知**见 [Robin Relay](https://github.com/lunarine-labs/MonitorSuite/tree/main/services/robin-relay) 和 [可选服务](docs/optional-services.md)。本地 Robin 交互可直接使用，报送事件、远程控制和手机提醒需要用户自己的 Relay。
- **Edge 直播间联动**见 [扩展配置](extensions/edge-live-guard/README.md)。

当前版本说明见 [Beta 6 发行说明](RELEASE.md)。项目由 Lunarine Labs 维护。源码维护和打包见 [发行维护](docs/releasing.md)。许可证和素材说明见 [第三方声明](NOTICE.md)。
