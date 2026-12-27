# Windows 发行维护

在干净的 Community 提交上构建。源码清单 `windows/community-source.txt` 列出每个受版本控制的文件，Windows 清单 `windows/windows-release.txt` 单独列出运行所需的固定文件。新增路径需要更新相应清单并通过 CI。

```powershell
python windows/build_release.py --check-source
python -m unittest discover -s windows -p "test_release_policy.py"
python windows/build_release.py <输出 ZIP>
```

构建与安装验收使用 Python 3.12 和 Node.js 24。脚本在独立目录执行 `npm ci` 与生产构建。Windows 暂存目录仅接收明确批准的文件、Dashboard 构建产物和 npm 许可证。构建器重新打开 ZIP，按暂存清单核对路径和每个文件的 SHA-256。上传附件前还需从解包结果验证安装、启动、停止、卸载和升级，并生成同名 Release 中的 `SHA256SUMS.txt`。

Robin Relay 的自建部署源码随 Community 仓库提供。Windows 包保留本地接入、Edge 扩展及 Hub。测试、开发示例、上游接口演示脚本和独立演示播放器仅保留在源码仓库。

修改 `RELEASE.md` 会触发临时 Windows 环境中的安装与升级验收。通过主分支 CI 后，从对应提交的 `windows-package-<完整提交 SHA>` 构件中取出内层 ZIP，核对日志中的 SHA-256，再按版本命名并生成校验文件。只为验证通过的提交建立标签。上传后从公开下载地址重新核对附件及校验文件。
