# AstrBot Computer Use

把本地 Windows 桌面的 CUA 能力接入 AstrBot。插件同时提供两种**互斥**的 CUA 运行时，
由 `runtime` 配置选择：`dsh`（DeepSeek Harness CUA，默认）或 `windows-mcp`（原 Windows-MCP）。
同一时刻只启动其中一个，加载失败直接报错，不会自动回退到另一个。

## 安装完整离线包

适用环境：原生 Windows 10/11 x64，AstrBot >=4.28,<5，并在需要控制的用户桌面会话中运行。
Windows 10 20H2 属于预期兼容范围，但本插件目前仅在 Windows 11 x64 上做过验证。
Windows ARM、32 位 Windows、Linux 容器和 WSL 不在此离线包的支持范围内。

1. 在 AstrBot 的插件管理页，通过 ZIP 上传安装 `astrbot_plugin_computer_use-0.2.0-win-x64.zip`。
2. 也可以先解压，把完整的 `astrbot_plugin_computer_use` 目录放到 AstrBot 的 `data/plugins/` 中。
3. 重载插件，或重新启动 AstrBot。完整包无需安装 Python、Node、uv、pip 或 Windows-MCP。
4. 将自己的账号设为 AstrBot 管理员，发送 `/winmcp status` 检查服务。
5. 选择支持工具调用的模型。使用截图需要模型支持图片输入；完全本地化时使用本地模型服务。

包内同时包含两套离线运行时：

- `runtime/dsh/`：DSH CUA 的 DeepSeek Harness 运行时（`deepseek-harness-runtime-bin==0.3.0rc2`
  的 win-x64 单 exe）和 `dsh-cua-windows==0.3.0-rc.2` native helper。不需要 Node。
- `runtime/python/`：CPython 3.14.0 x64、Windows-MCP 0.8.8 和已安装的完整依赖。

`requirements.txt` 有意不添加桌面依赖：这些库不会安装到 AstrBot 的 Python 环境中。
首次启动不下载依赖。浏览器、办公软件等操作目标不包含在包内；应在 Windows 中另行安装。
插件不会下载或附带大语言模型。

## 两种 CUA 运行时

| `runtime` | 工具 | 说明 |
| --- | --- | --- |
| `dsh`（默认） | `cua_get_api_reference`、`cua_run_code`、`cua_reset` | DeepSeek Harness CUA，代码模式；先读 API 参考，再用 TypeScript 程序操作窗口 |
| `windows-mcp` | `winmcp_*`（20+ 个平铺工具） | 原 Windows-MCP：Snapshot、Screenshot、Click、Type、Scroll、Shortcut、PowerShell、FileSystem…… |

DSH CUA 的 `cua_run_code` 在一个按 Agent 保留的 Node 程序环境里运行 TypeScript，全局 `cua`
对象提供应用/窗口对象 API；变量和 App/Window 对象跨调用保留，`cua_reset` 清空它们（保留已保存的
应用授权）。每次 `on_llm_request` 都会在系统提示里提醒模型先调用 `cua_get_api_reference`
读取 API 参考。DSH 运行时以 `DSH_CUA_CONSENT=allow` 启动（AstrBot 的 MCP client 不支持
elicit），通过 `blockSystemInput: false` 启用系统输入（`getCapabilities().systemInput` 为 true），并设
`DSH_PERMISSION_MODE=danger-full-access`（该打包下 DSH 的 Windows 文件沙箱不可用）。
`DSH_HOME` 与 `DSH_CUA_WORKSPACE` 在插件数据目录的 `dsh/` 下。

## 桌面控制提示

两种运行时在 Agent 操作桌面时，都会在屏幕顶部显示「Astrbot正在操控你的电脑」的蓝色半透明提示，
并在各显示器边缘绘制由深到浅的柔化蓝色光晕；提示层点击穿透，不阻挡桌面操作。

- `windows-mcp` 使用 Windows-MCP 原生的 `control_overlay`：在 AI 桌面租约期间显示，插件把标题
  和字体换成中文。
- `dsh` 通过 `--patch` 注入 `astrbot-control-indicator` 事件桥接器。它监听 `cua_run_code`
  发起的 CUA 调用，并驱动复用 Windows-MCP 同款提示美术的私有 Python 辅助进程。开始执行 CUA
  操作时显示，操作结束或失败后约 1.2 秒隐藏；`screenshot` 调用开始前先隐藏，截完不立即恢复。
  副标题是 `DeepSeek Harness CUA`，不显示 Windows-MCP 的接管快捷键（DSH 运行时没有接管热键）。

## 使用

| 指令 | 功能 |
| --- | --- |
| `/winmcp status` | 查看服务状态、当前运行时、工具数量和桌面归属 |
| `/winmcp start` | 启动选中的运行时并重新发现工具 |
| `/winmcp stop` | 撤销工具并停止当前运行时 |
| `/winmcp restart` | 停止后重新启动，用于恢复连接或解除异常暂停 |
| `/winmcp release` | 释放当前会话对桌面的占用，允许其他管理员会话接手（DSH 下会调用 `cua_reset`） |
| `/winmcp runtime dsh\|windows-mcp` | 热切换运行时；只在当前进程生效，不写回 `runtime` 配置 |

`runtime` 配置是默认值：修改后重载插件生效。`/winmcp runtime` 切换后，`/winmcp status`
会显示“运行时：dsh（runtime 配置：windows-mcp）”这样的偏差；AstrBot 重启或重载插件后回到
配置值。切换是互斥的：先撤销旧工具并停止旧进程，再启动新运行时。

注册的工具保留上游参数和图片结果：Windows-MCP 工具统一加 `winmcp_` 前缀；DSH 的三个工具
保持原名。DSH 的 `cua_run_code` 返回的 `isError` 是普通工具结果（模型可以继续观察），
只有连接异常、超时、取消这类结果不确定的失败才暂停并要求 `/winmcp restart`。

## 文件访问模式门禁

两种运行时的工具都只在会话的文件访问模式为“完全访问”（`full`）时可用。模式由 AstrBot
按会话维护，可在会话设置中切换；默认值取自 `provider_settings.file_access_default_mode`。

门禁分两层：

- 注入层：`on_llm_request` 在非 `full` 模式下从模型可见工具集中移除所有 CUA 工具，
  模型既看不到也调不到它们。注册本身不撤销，切回 `full` 后下一轮立即恢复。
- 执行层：每个工具在调用时重新读取当前会话的模式。此前已进入运行中 Agent 工具集的旧副本、
  子代理/交接工具集，以及切换模式前已注入的调用，都会收到 `PermissionError`。

`workspace`（工作区读写）与 `readonly`（只读）都会被拒绝。旧版 AstrBot 没有文件访问模式
（缺少 `astrbot.core.tools.fs_access`）时保持原有行为，不做门禁。

## 桌面归属与停止

所有工具都会在执行时检查 `event.is_admin()`，即使 WebUI 把某个工具设置为普通成员可用，
也不会绕过插件自己的管理员检查。模型参数不能指定调用者身份或关闭这些检查。

一台 Windows 桌面由第一个成功调用工具的“会话 + 管理员账号”占用。
其他会话的操作会被拒绝；需要管理员显式发送 `/winmcp release` 才能切换。
同一个会话内的桌面操作串行执行，避免两次输入同时操作焦点窗口。
该机制用于协调同一插件实例的调用，不能隔离其他本地程序或另一个 AstrBot 进程。
DSH 运行时在 `release` 时会调用 `cua_reset` 清空上一个占用者的程序环境。

调用取消、超时或连接异常后，插件暂停后续操作，不自动重放可能已执行的点击或输入。
检查桌面结果后用 `/winmcp restart` 恢复。停止服务不会撤销已经完成的输入，
也不保证终止上游工具此前启动的外部应用或命令。

## 配置与数据

| 配置 | 说明 |
| --- | --- |
| `runtime` | `dsh`（默认）或 `windows-mcp`；两种运行时互斥。修改后重载插件生效 |
| `python_path` | 仅 `windows-mcp` 使用：独立 Python 3.14+ 路径；完整包留空 |
| `startup_timeout` | 启动超时，1–300 秒（默认 90） |
| `tool_timeout` | 单次工具超时；0 表示按运行时默认（`dsh` 120 秒、`windows-mcp` 60 秒），也可填 1–600 秒 |

`tool_timeout` 仍受 AstrBot 当前工具超时（`context.tool_call_timeout`）限制，实际取两者较小值。
修改设置后重载插件。

运行数据位于 AstrBot 管理的 `data/plugin_data/astrbot_plugin_computer_use/`：

- `dsh/home/`：DSH 的 `DSH_HOME`（profile、会话日志、应用授权）。
- `dsh/workspace/`：`DSH_CUA_WORKSPACE` 及 `cua_run_code` 的工作目录。
- `dsh/cua-mcp.patch.yml`：通过 `--patch` 注入的 helperPath、`blockSystemInput` 与提示层配置，每次启动时按实际路径重写。
- `dsh/astrbot-control-indicator.mjs`：从插件源文件同步的 DSH 侧控制提示事件桥接器。
- `windows-mcp.toml`、`workspace/`、`temp/`：Windows-MCP 运行时数据。

Windows-MCP 的匿名遥测和 UIA watchdog 均强制关闭。DSH 运行时仅使用 stdio，不监听公网端口；
其程序工作目录在 `dsh/workspace/`。这不限制用户请求的网页访问或命令网络访问，也不改变
Windows 账户原有权限。控制管理员权限的目标程序可能仍需要 Windows 进程权限匹配；锁屏和
UAC 安全桌面不作为可操作环境。

## 构建与验证

在 Windows x64 上，使用带 pip 的 Python 运行：

```powershell
python scripts/build_offline.py
python -m unittest discover -s tests -v
python scripts/smoke_test.py
python scripts/smoke_test_dsh.py
ruff format .
ruff check .
```

首次构建需要联网下载官方 CPython、PyPI 依赖、`deepseek-harness-runtime-bin==0.3.0rc2`
的 win_amd64 wheel 与 `dsh-cua-windows-0.3.0-rc.2.tgz`；三者的版本与 SHA-256 保存在
`runtime/manifest.json`，Python 依赖的锁在 `scripts/requirements-win-x64.lock`。
后续构建按这些记录验证。完整包和源码包输出到 `dist/`，各附有 `.sha256` 校验文件。

`smoke_test.py` 在子进程中阻断对外 Python socket 连接，验证旧版 MCP 握手、工具发现、
控制状态查询、截图图像返回与进程退出。只截取屏幕左上角的 128×128 区域，
不发送键盘或鼠标输入，不保存截图内容，不依赖任何模型服务。
权限与生命周期测试使用 AstrBot 接口替身，不代表完整 WebUI 或所有应用操作都已经实测。

## 来源与许可

Windows-MCP 桌面工具来自 [CursorTouch/Windows-MCP](https://github.com/CursorTouch/Windows-MCP)；
DSH CUA 来自 [deepseek-harness](https://github.com/deepseek-ai/deepseek-harness) 的
`cua-mcp` profile、`deepseek-harness-runtime-bin` 0.3.0rc2 与 `dsh-cua-windows` 0.3.0-rc.2
native helper。插件采用 AstrBot 的 FunctionTool/MCPClient 接口接入，并保留图片结果。
各组件许可与版本见 `THIRD_PARTY_NOTICES.md`、`runtime/manifest.json` 及 `runtime/dsh/licenses/`。
