# Twitch 直播监控与录制

这是 MonitorSuite 的第四套监控模块，结构与现有监控一致：主程序、健康文件、看门狗、计划任务、飞书通知和网页历史记录。

## 初始状态

模块默认 `enabled: false`，没有填写 Twitch 凭据时只显示“待配置”，不会启动网络请求或影响现有监控。

## 启用步骤

1. 在 Twitch Developer Console 注册应用。
2. 把 `client_id`、`client_secret` 填入 `config.json`；如需 EventSub WebSocket，再填写用户 OAuth `user_access_token`。
3. 在网页添加 Twitch 主播登录名，例如 `shroud`，可设置备注及是否录制。
4. 从套件根目录运行 `Start-MonitorSuite.cmd`。将 Twitch 配置中的 `enabled` 设为 `true` 后，启动入口会纳入 Twitch 计划任务。
5. 将 `enabled` 改为 `true` 后启动任务。

没有用户令牌时，主程序会使用官方 Helix `Get Streams` 定时对账；有用户令牌时会额外启用 EventSub，并仍保留轮询兜底。

录像默认保存在 `apps/twitch-live/recordings`。密钥不要提交到 Git；正式上线建议移入已忽略的 `secrets.local.json`。
