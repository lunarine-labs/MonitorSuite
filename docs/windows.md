# Windows 使用手册

## 安装与首次启动

1. 把 Windows ZIP 完整解压到可写目录，整个 `MonitorSuite` 文件夹一起保留。系统无需管理员权限即可注册本用户的后台任务，前提是本机策略允许普通用户注册任务。
2. 双击 `Start-MonitorSuite.cmd`。它会列出缺少的工具，检测通过后在解压目录创建 Python 虚拟环境并下载所需软件包。初次下载需要联网。启动成功会打开 [本机监控中心](http://127.0.0.1:13000/)。
3. 首次进入按页面提示确认，点击「添加监控」。还没添加目标的服务会先等待配置。关掉浏览器后后台监控继续运行。

### 准备缺少的工具

可以使用电脑已经安装的兼容工具，也可以把独立副本放在下表的项目目录。启动脚本使用当前进程的 PATH，不会运行系统安装器或写入用户、系统 PATH。

| 工具 | 项目内位置 | 准备方式 |
| --- | --- | --- |
| Python 3.12 | `dependencies/python/python.exe` | 使用支持 `venv` 的正常 Python 3.12。使用 python.org 安装器时可选自定义目录，并关闭添加 PATH、安装 Launcher 及为所有用户安装等选项。请避开不带 `venv` 的 embeddable 包。已有 Python 也可以通过 `Start-MonitorSuite.cmd -PythonExe "完整路径"` 指定。 [Python 3.12 Windows 版本](https://www.python.org/downloads/release/python-31210/) |
| Node.js 24 或兼容的较新版本 | `dependencies/node/node.exe` 和 `npm.cmd` | 下载 Windows ZIP，将其中整个 Node.js 文件夹的内容放进 `dependencies/node`。 [Node.js 下载](https://nodejs.org/en/download/) |
| FFmpeg 与 ffprobe | `dependencies/ffmpeg/bin/ffmpeg.exe` 和 `ffprobe.exe` | 从 FFmpeg 下载页的 Windows builds 选择与本机架构匹配的包，保留同一发行包中的两个程序。 [FFmpeg 下载](https://ffmpeg.org/download.html) |

安装日志或报错留在启动窗口。服务日志和依赖下载缓存放在 `var/windows`。下载中断时重新运行 `Start-MonitorSuite.cmd`。已成功安装后，重复运行会打开已启动的实例或继续启动。

## 添加监控与设置录像

| 监控 | 在网页填写 | 录像目录与生效方式 |
| --- | --- | --- |
| B站动态 | 填 UP 主的数字 UID 和显示名称 | 只采集动态。公开动态可先匿名使用。 |
| B站直播 | 填直播房间号，按需勾选「整场录制」 | 默认放在 `%APPDATA%\monitorsuite_community_bili_live\recordings`。自定义时编辑 `apps/bili-live/config.json` 的 `record_dir`，使用绝对路径，JSON 中可写 `D:/录制/B站`。保存后按界面提示重启 B站直播。 |
| 抖音直播 | 粘贴分享链接或直播间 URL | 默认在抖音模块下的 `downloads`。启动过一次后，打开 `apps/douyin-recorder/config/config.ini`，把「录制设置」下的「直播保存路径(不填则默认)」设为可写目录。现有录像会留在原处。 |
| Twitch | 按 [可选服务](optional-services.md) 启用并填写自己的频道 | 默认放在 `apps/twitch-live/recordings`，可在同模块配置文件以 `record_dir` 指定。 |

管理网页会先显示配置预览，再提交更改。编辑配置文件前最好先正常停止监控，完成后再启动。直播时等录像结束再重启对应服务。添加目标后，可在监控卡片的「录制详情」查看录制与收尾状态。

## 登录与通知

- 初次可先核对网页上的活动记录与本机提醒。需要访问登录内容时，双击 `Login-Bilibili.cmd`，用自己的 B站 App 扫码。
- **B站直播飞书**将个人机器人 Webhook 填入 `apps/bili-live/config.json` 的 `feishu.webhook_url`，启用签名时填写 `feishu.webhook_secret`。保存后重启该模块。
- **B站动态飞书**在 `apps/bili-dynamic/config.yaml` 的 `feishu` 下填写 `webhook`，启用签名时填写 `secret`。使用引号包住 URL 和密钥。配置会在下一轮读取。
- 抖音通知渠道配置见 [录制器说明](../apps/douyin-recorder/MONITORSUITE.md) 与生成的 `config.ini`。ntfy、Hub 和手机联动属于可选服务。 [更多通知方式](optional-services.md)

可以先使用专门的测试聊天或通知主题，观察一次自己安排的开播事件和到达时间。录制器的运行状态与消息送达状态分别显示。配置、日志和带有凭据的备份请保存在本机。

## 日常使用与卸载

- 重新开机或登录后，双击 `Start-MonitorSuite.cmd` 恢复后台。查看运行状态可双击 `Check-Status.cmd`。
- 双击 `Stop-MonitorSuite.cmd` 停止服务。录制正在进行或无法确认状态时，先等待录制收尾或检查状态。状态检查故障且已独立确认没有活动录制时，可在安装目录终端运行 `Stop-MonitorSuite.cmd -ForceStop` 或 `Uninstall-MonitorSuite.cmd -ForceStop`。该参数跳过录制保护，使用时可能中断录制。
- 卸载时双击 `Uninstall-MonitorSuite.cmd`，确认任务已经移除后，单独备份要保留的配置、记录和录像，再删除解压目录。B站直播默认的数据目录在 `%APPDATA%\monitorsuite_community_bili_live`。
- 游戏新闻显示「暂时无法从 B站获取」时，网页和本机监控仍可正常工作，页面会保留上次成功获取的内容。面板上的「重试」会重新发起采集。


## 录制与重启保护

- B站直播启动录制后会检查媒体数据。源暂时失效时会单独重试该房间，短时间内的重复故障通知会按间隔重试。录制磁盘空间过低时，请先腾出空间。不要手动删除仍在写入的分段。
- 抖音某个房间连续查询失败或状态过期时，面板会标出该房间。请先检查该房间的地址和登录状态，其他房间可继续监控。
- 普通暂停或重启被拒绝时，先看面板中是否有直播、录制收尾或状态未知的目标。刚安装且明确没有监控目标的实例可以正常停止。
- 可在安装目录用 PowerShell 运行 `./tools/restart-bili-after-idle.ps1` 等待 B站直播空闲后重启。默认每 20 秒检查一次，连续 3 次确认空闲才执行。等待时可以按 Ctrl+C 取消。如果监控进程已更换，脚本会退出。

## 从 Beta 5 或更早版本升级到 Beta 6

1. 等待录制、转码和封装全部结束，再在旧目录运行 `Stop-MonitorSuite.cmd`。备份旧目录中的配置和历史文件，以及配置指向的录像目录。
2. 在旧目录卸载 Community 计划任务，再将 Beta 6 解压到一个新目录。安装前核对旧配置中的实际路径和通知设置。
3. 迁移所需模块的配置与历史，录制目录保持原位或手动更新路径。不要复制旧运行环境、依赖缓存和临时日志。B 站登录状态以 Windows 用户加密，存放在旧版 B 站直播模块目录。迁移配置后可使用新目录的 `Login-Bilibili.cmd` 重新登录。
4. 安装 Beta 6，启动后在 Dashboard 中确认监控列表、录像目录和可选集成设置。保留备份直到验证完成。

Dashboard 的自动配置快照按每个配置文件保留最近 10 份。快照可能包含通知地址或密钥，请按本机凭据文件保管。
