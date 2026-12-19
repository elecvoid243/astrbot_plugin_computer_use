# 两种互斥的 CUA 运行时，默认 DSH CUA

插件同时提供 DSH CUA 与 Windows-MCP 两种 CUA 运行时，由唯一配置项 `runtime` 选择，默认 `dsh`。同一时刻只激活一种：另一种的 MCP 进程不启动、工具不注册，激活失败直接报错而不回退。

管理员可以用 `/winmcp runtime <dsh|windows-mcp>` 热切换，但切换只改当前进程，不写回 `runtime` 配置；重载插件后回到配置值。运行时不提供 `dsh_path` 之类的自定义入口，只使用离线包自带的运行时。

## Considered Options

- 同时加载两套工具：工具面重叠、授权语义混淆，模型也容易混用，放弃。
- 只保留 DSH CUA：会丢掉 Windows-MCP 的 PowerShell、文件系统、注册表等系统级工具，放弃。
