# Edge 直播间防重复

用途：让 B站监控识别 Edge 后台标签页里已经打开的直播间，不靠窗口标题猜测。只同步房间编号到本机，不读 Cookie、不上传服务器。

## 安装

1. 在 Edge 打开 `edge://extensions`，开启开发人员模式，点“加载解压缩的扩展”。选择 `.\extensions\edge-live-guard\extension`。
2. 复制扩展 ID，然后在 PowerShell 运行：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\extensions\edge-live-guard\install.ps1 -ExtensionId 这里替换为扩展ID
```

3. 点扩展中的“重新同步”，应显示“已连接本机”和当前房间号。
4. B站监控需要在没有录制时重启一次加载检测代码；安装扩展本身不重启监控。

## 行为与范围

所有 Edge 窗口的匹配标签都会同步，开关标签立即更新，并每15秒刷新。监控仅信任45秒内的快照；过期或扩展缺席时回退原有检测。短房间号和真实房间号由监控已有候选列表匹配。本版只支持 B站，不改变录制开关。

多个 Edge 配置文件需要分别加载；无痕窗口需手动允许扩展在 InPrivate 中运行。桥接通过 Native Messaging 启动，关闭连接时清理快照；进程崩溃的快照会过期。

桥接只接受受限房间编号和实例 ID，无命令执行接口。安装器仅注册当前用户 `HKCU\Software\Microsoft\Edge\NativeMessagingHosts\com.monitorsuite.community_live_guard`。卸载时移除扩展及此专用注册表项即可；缓存目录是 `%APPDATA%\monitorsuite_community_bili_live\edge_tabs`。
