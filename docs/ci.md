# GitHub Actions CI

CI 会在面向 main 的 PR 和 main 更新时执行。Detect changes 使用 Git 的完整差异选择组件。只改仓库根部说明或 docs/ 时，组件任务跳过，CI gate 仍会返回结果。CI 文件、Windows 安装脚本或无法可靠判断的路径会触发完整验证。

| 检查 | Runner | 内容 |
| --- | --- | --- |
| Dashboard (Windows) | Windows Server 2025 | Node 24，按锁文件安装，生产构建，现有快速测试 |
| Dashboard ESLint | Ubuntu 24.04 | 执行 ESLint、TypeScript 检查和可选 Worker 构建，不部署到云端 |
| Python suites (Windows) | Windows Server 2025 | Python 3.12，分环境安装并执行 pip check。运行 B站动态、B站直播、抖音、Twitch、共享模块、Edge Bridge 和备份工具测试。FFmpeg 媒体测试使用本地合成数据，并检查计划任务归属和异常房间提示 |
| Robin Relay (Linux) | Ubuntu 24.04 | 生成类型、类型检查、Wrangler 离线构建和现有 Miniflare 测试 |
| CI gate | Ubuntu 24.04 | 要求变更识别成功、选中的任务成功、未选中的任务按预期跳过 |

Python 回归通过 `tools/run_offline_tests.py` 执行。它会拦截测试进程中可观测的外部网络请求，包括后台线程捕获并忽略的异常。原生程序和独立子进程仍需分别使用本机测试源与空配置。

## main 分支门禁

main 要求由 GitHub Actions 提供的 **CI gate** 通过。Dashboard 被选中时，Windows 构建和 Dashboard ESLint 都必须成功。Dashboard 未被选中时，两项都必须是 `skipped`。Python 和 Robin Relay 同样按各自的路径选择检查结果。任务失败、取消，或执行状态与路径选择不符，都会使 CI gate 失败。纯文档 PR 在变更识别成功、组件任务按预期跳过时通过。

Dashboard ESLint 的原始输出仍可在对应任务日志查看。CodeQL 和 Dependabot 继续独立报告安全问题。

## 工作流权限

工作流在 GitHub 托管的标准 Runner 上执行，使用只读仓库令牌。检出不持久化凭据，CI gate 无令牌权限。没有引用 GitHub Secrets，也不连接真实监控账号、飞书机器人、Cloudflare 资源或生产计划任务。缓存的是 npm 和 pip 的下载内容，依赖安装仍按项目清单执行。GitHub 官方 Action 均固定到完整提交 SHA。Windows FFmpeg 固定版本并在解压前验证 SHA-256。更新 Action 时，请核对官方发布标签对应的提交。


修改发行说明、安装入口、Windows 或 CI 文件时，Python 任务还会在 GitHub 托管的临时 Windows 机器上构建 ZIP。它会用空配置验证全新安装，再从固定 SHA-256 的 Beta 5 迁移设置，检查四个网页、API、三套监控心跳、计划任务、空闲重启后进程和心跳是否更新，以及正常停止卸载。测试不在自托管机器上运行。只有主分支推送才保留已验收的 ZIP，保存 7 天，不自动发布版本。

每次 PR 或主分支 CI 都执行 Community 源码与发行清单检查，即使改动仅包含文档。该任务比较提交树和源码白名单，检查 Windows 清单的必需文件、越界路径和常见隐私风险，并运行打包策略回归测试。CI gate 要求该任务成功。
