# DSH CUA 复用 cua-mcp 而不是移植

DSH CUA 运行时把 `dsh --profile cua-mcp` 当作 MCP stdio 服务器接入，只暴露它的三个工具，不重写 CUA 实现。它的对象 API、应用 consent、持久 `cua_run_code` 环境和原生 helper 都锁在 DSH 运行时与 Cordis 里，而 cua-mcp 已经把这些原样包在 MCP 后面。配套决定：用 `DSH_CUA_CONSENT=allow`（AstrBot 的 MCP client 不支持 elicitation），靠插件现有的管理员与 full-access 门禁兜底；保留单连接，换 owner 时调用 `cua_reset`；在每次请求的系统提示里提醒先读 `cua_get_api_reference`。

`cua_run_code` 返回的 `isError` 是一份普通工具结果，不暂停运行时；只有连接异常、超时、取消这类结果不确定的失败才沿用 `_paused` 并要求 `/winmcp restart`。
