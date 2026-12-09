# Windows 发行维护

在干净的 Community 提交上构建。源码清单 `windows/community-source.txt` 列出每个受版本控制的文件，Windows 清单 `windows/windows-release.txt` 单独列出运行所需的固定文件。新增路径需要更新相应清单并通过 CI。

```powershell
python windows/build_release.py --check-source
python -m unittest discover -s windows -p "test_release_policy.py"
python windows/build_release.py <输出 ZIP>
```

构建需要 Python 3.12+ 和 Node.js 24+。脚本在独立目录执行 `npm ci` 与生产构建。Windows 暂存目录仅接收明确批准的文件、Dashboard 构建产物和 npm 许可证。构建器重新打开 ZIP，按暂存清单核对路径和每个文件的 SHA-256。上传附件前还需从解包结果验证安装、启动、停止、卸载和升级，并生成同名 Release 中的 `SHA256SUMS.txt`。

Robin Relay 的自建部署源码随 Community 仓库提供。Windows 包保留本地接入、Edge 扩展及 Hub。

Beta 3 使用独立的 Community Git 历史。维护者需确认源码和发行验收报告后才安排远端迁移及正式发布。
