# AstrBot Computer Use

AstrBot 的桌面操作插件把本地 Windows 桌面的 CUA 能力按 MCP 接入，提供互斥的两种 CUA 运行时。

## Language

**CUA runtime**:
One of the two mutually exclusive backend integrations through which the plugin exposes Computer Use: the DSH CUA runtime or the Windows-MCP runtime.
_Avoid_: backend, provider, engine

**DSH CUA runtime**:
The default CUA runtime: DeepSeek Harness Computer Use served as `dsh --profile cua-mcp`, exposing `cua_get_api_reference`, `cua_run_code`, and `cua_reset`.
_Avoid_: DSH runtime, dsh 款, cua-mcp runtime

**Windows-MCP runtime**:
The alternative CUA runtime: the flat `winmcp_*` tool set served by Windows-MCP 0.8.8.
_Avoid_: legacy runtime, winmcp

**Runtime selection**:
The single `runtime` setting that names the active CUA runtime. A failed activation never falls back to the other runtime.
_Avoid_: mode, switch

**Desktop owner**:
The conversation-and-administrator pair that currently holds the exclusive desktop lease.
_Avoid_: session, user

**CUA program**:
A TypeScript program submitted through `cua_run_code`; its variables and application/window objects persist until `cua_reset`, connection loss, or the DSH CUA runtime is stopped.
_Avoid_: script, task
