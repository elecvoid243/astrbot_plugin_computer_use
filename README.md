# AstrBot Windows MCP

把本机 Windows-MCP 的桌面工具接入 AstrBot。插件自动启动、发现和注册工具，
停用或重载时回收工具并停止私有 MCP 进程。AstrBot 自己负责 Agent 推理；插件不调用额外的云模型。

## 安装完整离线包

适用环境：原生 Windows 10/11 x64，AstrBot >=4.28,<5，并在需要控制的用户桌面会话中运行。
Windows 10 20H2 属于预期兼容范围，但本插件目前仅在 Windows 11 x64 上做过验证。
Windows ARM、32 位 Windows、Linux 容器和 WSL 不在此离线包的支持范围内。

1. 在 AstrBot 的插件管理页，通过 ZIP 上传安装 `astrbot_plugin_computer_use-0.1.2-win-x64.zip`。
2. 也可以先解压，把完整的 `astrbot_plugin_computer_use` 目录放到 AstrBot 的 `data/plugins/` 中。
3. 重载插件，或重新启动 AstrBot。完整包无需安装 Python、uv、pip 或 Windows-MCP。
4. 将自己的账号设为 AstrBot 管理员，发送 `/winmcp status` 检查服务。
5. 选择支持工具调用的模型。使用截图需要模型支持图片输入；完全本地化时使用本地模型服务。

包内包含独立的 CPython 3.14.0 x64、Windows-MCP 0.8.8 和已安装的完整依赖。
`requirements.txt` 有意不添加桌面依赖：这些库不会安装到 AstrBot 的 Python 环境中。
首次启动不下载依赖。浏览器、办公软件等操作目标不包含在包内；应在 Windows 中另行安装。
插件不会下载或附带大语言模型。

## 使用

| 指令 | 功能 |
| --- | --- |
| `/winmcp status` | 查看服务状态、工具数量和桌面归属 |
| `/winmcp start` | 启动服务并重新发现工具 |
| `/winmcp stop` | 撤销工具并停止私有服务 |
| `/winmcp restart` | 停止后重新启动，用于恢复连接或解除异常暂停 |
| `/winmcp release` | 释放当前会话对桌面的占用，允许其他管理员会话接手 |

注册的工具保留上游参数和图片结果，名称统一加 `winmcp_` 前缀，例如：

- `winmcp_Screenshot`：截图，直接把图像内容交给 AstrBot 的工具图片处理流程。
- `winmcp_Snapshot`：读取窗口、可访问性树和可选截图。
- `winmcp_Click`、`winmcp_Type`、`winmcp_Scroll`、`winmcp_Shortcut`：鼠标、输入、滚动和快捷键。
- 其余工具随上游发现结果注册，包括应用、文件和命令执行能力。

可以向 Agent 描述任务，例如“先截图看看当前窗口”或“打开记事本并输入测试文字”。
需要让当前 Agent 的工具集允许使用该插件；无需在 MCP 管理页面另行添加同一个服务。

## 文件访问模式门禁

桌面工具只在会话的文件访问模式为“完全访问”（`full`）时可用。模式由 AstrBot 按会话维护，
可在会话设置中切换；默认值取自 `provider_settings.file_access_default_mode`。

门禁分两层：

- 注入层：`on_llm_request` 在非 `full` 模式下从模型可见工具集中移除全部 `winmcp_*` 工具，
  模型既看不到也调不到它们。注册本身不撤销，切回 `full` 后下一轮立即恢复。
- 执行层：每个工具在调用时重新读取当前会话的模式。此前已进入运行中 Agent 工具集的旧副本、
  子代理/交接工具集，以及切换模式前已注入的调用，都会收到 `PermissionError`。

`workspace`（工作区读写）与 `readonly`（只读）都会被拒绝。旧版 AstrBot 没有文件访问模式
（缺少 `astrbot.core.tools.fs_access`）时保持原有行为，不做门禁。
（2026-11-08，elecvoid243）

## 桌面归属与停止

所有工具都会在执行时检查 `event.is_admin()`，即使 WebUI 把某个工具设置为普通成员可用，
也不会绕过插件自己的管理员检查。模型参数不能指定调用者身份或关闭这些检查。

一台 Windows 桌面由第一个成功调用工具的“会话 + 管理员账号”占用。
其他会话的操作会被拒绝；需要管理员显式发送 `/winmcp release` 才能切换。
同一个会话内的桌面操作串行执行，避免两次输入同时操作焦点窗口。
该机制用于协调同一插件实例的调用，不能隔离其他本地程序或另一个 AstrBot 进程。

Windows-MCP 取得桌面控制权时，顶部会显示“Astrbot正在操作你的电脑”。
提示标题优先使用系统内置的微软雅黑、黑体或宋体；如果没有中文字体，标题可能无法正确显示。
边缘光晕、提示显示时机和原有的用户接管快捷键保持 Windows-MCP 的默认行为。

调用取消、超时或连接异常后，插件暂停后续操作，不自动重放可能已执行的点击或输入。
检查桌面结果后用 `/winmcp restart` 恢复。停止服务不会撤销已经完成的输入，
也不保证终止上游工具此前启动的外部应用或命令。

## 配置与数据

完整包的 `python_path` 留空。源码包不包含运行环境，需要自行准备安装了
`windows-mcp==0.8.8` 的独立 Python 3.14+，再配置其解释器路径。
`startup_timeout` 和 `tool_timeout` 范围为 1–300 秒；单次工具时间还受 AstrBot 的超时限制。
修改设置后重载插件。

运行数据位于 AstrBot 管理的 `data/plugin_data/astrbot_plugin_computer_use/`：

- `windows-mcp.toml`：本插件独立的上游配置，不读取用户已有的 Windows-MCP 配置。
- `workspace/`：私有服务的工作目录。
- `temp/`：临时文件和 COM 等运行时缓存。

上游匿名遥测和 UIA watchdog 均强制关闭。服务仅使用 stdio，不监听公网端口。
这不限制用户请求的网页访问或命令网络访问，也不改变 Windows 账户原有权限。
控制管理员权限的目标程序可能仍需要 Windows 进程权限匹配；锁屏和 UAC 安全桌面不作为可操作环境。

## 构建与验证

在 Windows x64 上，使用带 pip 的 Python 运行：

```powershell
python scripts/build_offline.py
python -m unittest discover -s tests -v
python scripts/smoke_test.py
ruff format .
ruff check .
```

首次构建需要联网下载官方 CPython 和 PyPI 依赖，并生成包含版本与 SHA-256 的
`scripts/requirements-win-x64.lock`。后续构建按锁文件验证依赖。
完整包和源码包输出到 `dist/`，各附有 `.sha256` 校验文件。

`smoke_test.py` 在子进程中阻断对外 Python socket 连接，验证旧版 MCP 握手、工具发现、
控制状态查询、截图图像返回与进程退出。只截取屏幕左上角的 128×128 区域，
不发送键盘或鼠标输入，不保存截图内容，不依赖任何模型服务。
权限与生命周期测试使用 AstrBot 接口替身，不代表完整 WebUI 或所有应用操作都已经实测。

## 来源与许可

桌面操作由 [CursorTouch/Windows-MCP](https://github.com/CursorTouch/Windows-MCP) 提供。
插件采用 AstrBot 的 FunctionTool/MCPClient 接口接入，并保留图片结果。
Windows-MCP、CPython 和各依赖的许可与版本见 `THIRD_PARTY_NOTICES.md`、
`runtime/manifest.json`、`runtime/requirements.lock` 及各依赖的 dist-info 目录。
