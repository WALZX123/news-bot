# 新闻工作台

从[项目根目录](../README.md#日常入口)双击启动工作台，或直接进入新闻库、事件与选题、来源管理、发布台、简报草稿、推送批次、周期报告、自动化运行和系统设置。本目录的启动和停止脚本与根目录共用同一服务。

- 新闻库支持筛选、摘要、证据核对和同事件候选。将选稿带到[事件与选题](../docs/RESEARCH.md)保存时间线与笔记，或在发布台预览并确认发送。
- 草稿和选题存放在 workbench/runtime/drafts.sqlite3。保存草稿不会发送消息。新闻、批次和报告使用 MySQL。
- 来源管理展示访问限制和健康历史。自动化运行可查看任务和模型用量，系统设置可调整预算。仅采集模式不调用模型。

## 启动与更新

在本目录运行以下命令，前台启动后按提示访问。也可使用 `./start.ps1 -Action Open -Page research` 在 Chrome 直接打开选题。

~~~powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass -Force
.\start.ps1
~~~

按启动窗口显示的地址在 Chrome 中打开。双击 `启动工作台.cmd` 会自动启动并打开 Chrome。停止时可双击 `停止工作台.cmd`，或在启动窗口按 Ctrl+C。网页优先使用 `4380`，端口被占用时使用系统分配的端口。可在当前进程中通过 `NEWS_WORKBENCH_PORT` 设置首选端口，值为 `0` 时直接使用空闲端口。FastAPI 每次会绑定一个空闲端口。两个服务都监听本机回环地址，数据服务需要启动器生成的内部会话密钥。

启动脚本比较页面源码、构建产物及服务代码的内容指纹。首次使用或页面变动时调用本地 TypeScript 和 Vite 构建，无需联网安装。旧实例与当前代码不一致时，先保存编辑并停止工作台，再重新打开。状态查询和停止操作无需构建。更新依赖锁文件后先执行 `npm.cmd ci`。

旧环境升级请在项目根目录执行 `.\.venv\Scripts\python.exe -m pip install -r workbench/backend/requirements.lock` 并重启工作台，补齐 MySQL 8 完整认证所需的 RSA 支持。

## 重建

依赖和重建步骤见 [新闻机器人快速开始](../README.md#windows-快速开始)。默认从 `../config.yaml` 读取配置，也可以用 `NEWS_BOT_HOME` 指定其他机器人目录。运行日志位于 `runtime`，清理前先备份其中的草稿库。
