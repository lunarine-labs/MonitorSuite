# Tools

这里放人工执行、低频使用的维护工具，而不是开机常驻入口。

当前 `restart-bili-after-idle.ps1` 用于特定空闲场景下的 B站服务维护。执行工具前先阅读参数、确认当前录制状态和目标任务；新增可能删除、覆盖或停止进程的工具时，应提供预览/干运行或明确的恢复方法。

`login_bilibili_qr.py`：用B站App扫码授权，Cookie和刷新令牌一起存入共用DPAPI文件，动态YAML不再写Cookie明文。终端只输出状态和二维码图片路径，不打印凭据；验证登录有效且收到刷新令牌后才更新。旧配置以DPAPI加密保存在 `var/bili-login`；不自动重启业务进程。使用动态模块 `.runtime/Scripts/python.exe` 运行（其环境已有 requests、qrcode、Pillow）。正常续期由动态主循环处理，不另建计划任务。

## 源码仓库的独立加密备份

`backup_monitor_suite.py` 随 Git 源码仓库提供，需要 Git、Python 3.12 和 PyCryptodome。Windows ZIP 用户请使用 Dashboard 的配置备份。源码（含未提交文件）、Git 全历史、配置/DPAPI凭据文件、历史/通知数据库和计划任务定义备份到独立盘。SQLite 使用在线一致性快照，不停监控，不复制录像、依赖、通用日志或待执行控制命令。文件之间是在线逐个快照，不承诺同一毫秒的全局事务。

```powershell
& .\apps\douyin-recorder\.runtime\Scripts\python.exe -B .\tools\backup_monitor_suite.py backup --root . --destination ..\local-backups
```

每次创建新时间目录，不覆盖旧备份；ZIP 生成、加密校验和 SQLite 快照使用内存，不落含凭据的明文临时 ZIP 或校验解压目录。压缩包上限 256 MiB。恢复目录含依赖清单，按说明在目标位置新建 Python 环境。独立恢复工具检查全部文件/ZIP 校验、SQLite、Git bundle 和三个入口语法；`verification.json` 是本次验收结果。手动恢复仍会把文件解压至指定空目录，不会覆盖现有配置、启动任务或群发旧通知。

加密绑定当前 Windows 账户及其用户配置文件，适合 E 盘损坏后在原系统恢复；**不等于重装/换电脑后凭据仍可解密**，届时需要重新授权。默认不自动删除旧备份，也未创建定时任务。录像原文件、云端 D1/DO 数据、浏览器 IndexedDB/音频偏好及外部依赖不在这份备份内。

## B 站完整成品的原片归档

archive_bili_recordings.py 默认列出候选。显式传入 --apply 才会归档。成品至少保留原片七天。工具比较成品与原片时长，完整解码 MP4，通过后按 SHA-256 校验独立盘上的原片副本。清单写入归档位置后才释放原盘的副本。部分录像、失败场次和近期录像继续保留原片。

参数 --record-dir 指向录制目录，--archive-dir 指向已创建的独立卷归档目录。可重复指定 --session，按会话编号处理。

急需给录制盘腾空间时，可加 --move-finished-mp4，只移动七天前已完成的 MP4，并在清单里记下新路径。它会先抽查播放，再用 SHA-256 核对复制前后的文件。原 FLV 保留在录制盘。F 盘断开时面板暂时读不到移出的成品，重新接入即可。
