# MonitorSuite Community v1.0.0-beta.5

Beta 5 更新了 Windows 面板、录制结束后的脚本处理和 Robin 依赖。继续提供原版面板和 `/v2`，沿用原有的监控、提醒与录制配置。

## 使用变化

- 抖音录制结束后，自定义脚本如果超时，Windows 停止进程树失败时会尝试清理本次脚本已识别的子进程并记录失败原因。录制和封装策略保持不变。
- Windows 面板使用独立的 Node.js 构建，缩短服务器端文件名。打包遇到不可读取的文件时会停止。面板和 Hub 识别新版静态资源目录，代理访问仍受原有页面权限限制。Hub 会保留明确的输入提示，遇到未预期的内部异常时只返回通用错误。
- B站扫码登录继续生成 PNG，安装时无需为生成二维码额外安装 Pillow。通知冷却测试不会启动真实的 ntfy 或电话通知线程。
- Robin 使用系统证书校验，HTTPS 连接最低使用 TLS 1.2。自建 Relay 更新 Wrangler 和 Miniflare，保留离线恢复、重复确认和广播重试测试。Beta 4 已完成的数据库迁移无需重复执行。
- 更新 React、Vinext、Vite 及相关构建依赖。Windows 下载包启动时只安装网页运行依赖。项目默认不会部署 Worker 或公开本机面板。

## 安装与升级

需要 Python 3.12、Node.js 24（含 npm）、FFmpeg 和 ffprobe。初次启动需要联网安装依赖。下载 ZIP 和同版 `SHA256SUMS.txt`，在 PowerShell 用 `Get-FileHash -Algorithm SHA256 .\MonitorSuite-Windows-v1.0.0-beta.5.zip` 核对后完整解压，双击 `Start-MonitorSuite.cmd`。

旧版用户请等录像和封装结束，正常停止旧实例，备份配置、历史与录像，再从原目录卸载 Community 任务。新版本解压到新目录，迁移配置前核对保存路径。确认新面板和监控正常前请保留原目录。详见 [Windows 使用说明](docs/windows.md)。

## 验证范围

自动测试使用空配置、模拟通知、本机服务与合成音视频。三方平台的真实开播、个人账号登录、外部通知送达与自建云端服务仍取决于用户环境。Hub 目前只建议本机使用。
