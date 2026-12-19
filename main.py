"""Expose the two exclusive Computer Use runtimes through AstrBot."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path
from typing import Any

from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star, StarTools
from astrbot.core.agent.mcp_client import MCPClient, MCPTool

from .access import FULL_ACCESS, config_of, effective_mode
from .runtime import (
    DEFAULT_RUNTIME,
    RUNTIME_DSH,
    SERVER_NAME,
    build_dsh_mcp_config,
    build_windows_mcp_config,
    normalize_runtime,
)

TOOL_NAME_PREFIX = "winmcp_"

DSH_API_REFERENCE_REMINDER = (
    "Computer Use is available through the cua tools. Before the first cua_run_code "
    "call in a conversation, call cua_get_api_reference (no arguments) to read the "
    "cua API reference; it is the only complete description of the cua object."
)


class CuaTool(MCPTool):
    """Enforce administrator, full-access and ownership rules on every call."""

    def __init__(self, tool: Any, plugin: ComputerUsePlugin, name: str) -> None:
        """Retain the upstream schema and bind this activation's MCP connection.

        Args:
            tool: Tool discovered from the active CUA runtime.
            plugin: Plugin owning this connection and the shared desktop.
            name: Model-facing tool name (prefixed for the Windows-MCP runtime).
        """
        super().__init__(tool, plugin._client, SERVER_NAME)
        self.name = name
        self.plugin = plugin
        self.generation = plugin._generation

    async def call(self, context: Any, **kwargs: Any) -> Any:
        """Authorize the caller and execute one desktop operation without replay.

        Args:
            context: AstrBot context containing the trusted calling event.
            **kwargs: Arguments matching the original upstream MCP schema.

        Returns:
            The original MCP result, including any screenshot image content.

        Raises:
            PermissionError: The event is missing, is not an administrator, or
                the conversation is not in full file access mode.
            RuntimeError: The runtime is stopped, paused, busy, or disconnected.
            asyncio.CancelledError: The caller cancels an in-flight operation.
        """
        event = getattr(context.context, "event", None)
        if event is None or not event.is_admin():
            raise PermissionError(
                "Computer Use tools require an AstrBot administrator."
            )
        origin = getattr(event, "unified_msg_origin", "")
        sender = event.get_sender_id()
        if not isinstance(origin, str) or not origin.strip() or not sender:
            raise PermissionError("Computer Use tools require a trusted chat identity.")
        # Layer two of the file-access gate: the schema hook may have been
        # bypassed (retained tool set, subagent handoff, mode switch mid-turn),
        # so authority is re-checked against the caller's live conversation.
        mode = await effective_mode(
            origin,
            config_of(
                getattr(getattr(context, "context", None), "context", None),
                origin,
            ),
        )
        if mode != FULL_ACCESS:
            raise PermissionError(
                "Computer Use tools require full file access mode; this "
                f"conversation is in '{mode}' mode. Switch the conversation's "
                "file access mode to full access to use the desktop."
            )
        plugin = self.plugin
        owner = (origin, str(sender))
        async with plugin._operation_lock:
            if not plugin._enabled or self.generation != plugin._generation:
                raise RuntimeError("Computer Use is stopped. Use /winmcp start.")
            if plugin._paused:
                raise RuntimeError(
                    "Computer Use is paused after an uncertain result. Use /winmcp restart."
                )
            if plugin._owner is not None and plugin._owner != owner:
                raise RuntimeError(
                    "Another chat owns the desktop. An administrator must use /winmcp release first."
                )
            session = self.mcp_client.session
            if session is None:
                raise RuntimeError("Computer Use disconnected. Use /winmcp restart.")
            plugin._owner = owner
            timeout = min(float(context.tool_call_timeout), plugin._tool_timeout)
            try:
                # Input actions are not idempotent; a lost response must never replay them.
                return await session.call_tool(
                    name=self.mcp_tool.name,
                    arguments=kwargs,
                    read_timeout_seconds=timedelta(seconds=max(0.1, timeout)),
                )
            except asyncio.CancelledError:
                if self.generation == plugin._generation:
                    plugin._paused = True
                raise
            except Exception as exc:
                if self.generation == plugin._generation:
                    plugin._paused = True
                raise RuntimeError(
                    "Computer Use result is uncertain; no automatic retry was performed. "
                    "Inspect the desktop, then use /winmcp restart."
                ) from exc


class ComputerUsePlugin(Star):
    """Own the active CUA runtime, discovered tools, and exclusive desktop lease."""

    def __init__(self, context: Context, config: dict[str, Any] | None = None) -> None:
        """Prepare plugin state without starting the selected runtime.

        Args:
            context: AstrBot plugin context.
            config: Optional runtime selection, interpreter path, and timeouts.
        """
        super().__init__(context)
        self._settings = config if config is not None else {}
        self._client: MCPClient | None = None
        self._tools: list[CuaTool] = []
        self._lifecycle_lock = asyncio.Lock()
        self._operation_lock = asyncio.Lock()
        self._enabled = False
        self._paused = False
        self._owner: tuple[str, str] | None = None
        self._generation = 0
        self._tool_timeout = 60.0
        self._active_runtime: str | None = None
        self._runtime_override: str | None = None

    def _configured_runtime(self) -> str:
        """Return the validated runtime setting; dsh is the default."""
        return normalize_runtime(self._settings.get("runtime", DEFAULT_RUNTIME))

    def _effective_runtime(self) -> str:
        """Return the runtime this process will activate."""
        return self._runtime_override or self._configured_runtime()

    def _resolve_tool_timeout(self, runtime: str) -> float:
        """Resolve the per-call timeout budget for one runtime.

        Args:
            runtime: Canonical runtime name.

        Returns:
            Positive timeout in seconds (120 for dsh, 60 for windows-mcp by
            default; zero in configuration selects the runtime default).

        Raises:
            ValueError: The configured value is not a number in range.
        """
        raw = self._settings.get("tool_timeout", 0)
        try:
            timeout = float(raw)
        except (TypeError, ValueError) as exc:
            raise ValueError("tool_timeout must be a number of seconds.") from exc
        if timeout == 0:
            timeout = 120.0 if runtime == RUNTIME_DSH else 60.0
        if not 1 <= timeout <= 600:
            raise ValueError(
                "tool_timeout must be between 1 and 600 seconds (0 for the runtime default)."
            )
        return timeout

    async def initialize(self) -> None:
        """Start the selected runtime and publish only administrator-guarded tools.

        Raises:
            ValueError: A setting is invalid or the runtime is not independent.
            FileNotFoundError: The bundled runtime is missing.
            RuntimeError: Windows is unsupported or a tool name is already in use.
            Exception: MCP initialization fails or exceeds the startup timeout.
        """
        generation = self._generation
        async with self._lifecycle_lock:
            if self._enabled or generation != self._generation:
                return
            runtime = self._effective_runtime()
            startup_timeout = float(self._settings.get("startup_timeout", 90))
            self._tool_timeout = self._resolve_tool_timeout(runtime)
            if not 1 <= startup_timeout <= 300:
                raise ValueError("Timeouts must be between 1 and 300 seconds.")
            if runtime == RUNTIME_DSH:
                config = build_dsh_mcp_config(
                    Path(__file__).resolve().parent,
                    StarTools.get_data_dir(SERVER_NAME),
                    self._settings,
                )
            else:
                config = build_windows_mcp_config(
                    Path(__file__).resolve().parent,
                    StarTools.get_data_dir(SERVER_NAME),
                    self._settings,
                )
            client = MCPClient()
            self._client = client
            try:
                await asyncio.wait_for(
                    client.connect_to_server(config, SERVER_NAME), startup_timeout
                )
                await client.list_tools_and_save()
                if generation != self._generation:
                    await client.cleanup()
                    self._client = None
                    return
                tools = [
                    CuaTool(
                        tool,
                        self,
                        str(tool.name)
                        if runtime == RUNTIME_DSH
                        else f"{TOOL_NAME_PREFIX}{tool.name}",
                    )
                    for tool in client.tools
                ]
                if not tools:
                    raise RuntimeError(f"{runtime} returned no tools.")
                manager = self.context.get_llm_tool_manager()
                existing = {tool.name for tool in manager.func_list}
                if any(tool.name in existing for tool in tools):
                    raise RuntimeError(
                        "A Computer Use tool name is already registered."
                    )
                self._tools = tools
                self.context.add_llm_tools(*tools)
                self._owner = None
                self._paused = False
                self._enabled = True
                self._active_runtime = runtime
                self.logger.info(
                    "%s runtime started with %d administrator-only tools.",
                    runtime,
                    len(tools),
                )
            except BaseException:
                registered = {id(tool) for tool in self._tools}
                manager = self.context.get_llm_tool_manager()
                manager.func_list = [
                    tool for tool in manager.func_list if id(tool) not in registered
                ]
                self._tools = []
                self._client = None
                self._active_runtime = None
                await client.cleanup()
                raise

    @filter.on_llm_request()
    async def gate_desktop_tools(self, event: AstrMessageEvent, req: Any) -> None:
        """Withhold CUA tools unless the chat has full access; add the DSH reminder.

        Only the model-visible tool set is filtered; the registered tools stay
        in the manager so the next turn re-evaluates the conversation's mode.
        Copies retained by a running Agent are still rejected at call time.

        Args:
            event: Trusted event of the conversation owning this request.
            req: Provider request whose ``func_tool`` is about to be sent.
        """
        tool_set = getattr(req, "func_tool", None)
        tools = list(getattr(tool_set, "tools", None) or ())
        active_names = {tool.name for tool in self._tools}
        targets = [
            tool.name
            for tool in tools
            if str(getattr(tool, "name", "")) in active_names
        ]
        if not targets:
            return
        umo = str(getattr(event, "unified_msg_origin", "") or "")
        mode = await effective_mode(umo, config_of(self.context, umo))
        if mode == FULL_ACCESS:
            if self._enabled and self._active_runtime == RUNTIME_DSH:
                prompt = getattr(req, "system_prompt", None)
                if isinstance(prompt, str) and "cua_get_api_reference" not in prompt:
                    req.system_prompt = (
                        f"{prompt}\n\n{DSH_API_REFERENCE_REMINDER}"
                        if prompt
                        else DSH_API_REFERENCE_REMINDER
                    )
            return
        remove_tool = getattr(tool_set, "remove_tool", None)
        if callable(remove_tool):
            for name in targets:
                remove_tool(name)
        else:
            tool_set.tools = [
                tool for tool in tools if getattr(tool, "name", "") not in targets
            ]
        self.logger.debug(
            "Computer Use withheld %d desktop tool(s): %s is in %s file access mode.",
            len(targets),
            umo,
            mode,
        )

    async def _reset_dsh_program(self) -> None:
        """Clear the retained cua program state before the desktop owner changes."""
        if not self._enabled or self._active_runtime != RUNTIME_DSH:
            return
        session = getattr(self._client, "session", None) if self._client else None
        if session is None:
            return
        await asyncio.wait_for(
            session.call_tool(name="cua_reset", arguments={}),
            timeout=self._tool_timeout,
        )

    @filter.command("winmcp")
    @filter.permission_type(filter.PermissionType.ADMIN)
    async def control(
        self, event: AstrMessageEvent, action: str = "status", value: str = ""
    ):
        """Inspect, start, stop, restart, release, or switch the CUA runtime.

        Args:
            event: Trusted administrator command event.
            action: status, start, stop, restart, release, or runtime.
            value: Runtime name for the ``runtime`` action.

        Yields:
            A command response describing the resulting service state.
        """
        if not event.is_admin():
            yield event.plain_result("仅 AstrBot 管理员可以管理 Computer Use。")
            return
        try:
            if action == "runtime":
                try:
                    target = normalize_runtime(value)
                except ValueError:
                    yield event.plain_result("用法：/winmcp runtime dsh|windows-mcp")
                    return
                if self._enabled and self._active_runtime == target:
                    yield event.plain_result(f"当前已在运行 {target} 运行时。")
                    return
                if self._operation_lock.locked():
                    yield event.plain_result(
                        "桌面操作仍在执行，请等待完成后再切换运行时。"
                    )
                    return
                configured = self._configured_runtime()
                await self.terminate()
                self._runtime_override = None if target == configured else target
                await self.initialize()
                suffix = (
                    ""
                    if target == configured
                    else f"（runtime 配置仍为 {configured}，重载插件后恢复配置值）"
                )
                yield event.plain_result(
                    f"已切换到 {target} 运行时{suffix}。此切换仅在当前进程有效。"
                )
                return
            if action in {"start", "restart"}:
                if action == "restart":
                    await self.terminate()
                await self.initialize()
            elif action == "stop":
                await self.terminate()
            elif action == "release":
                if self._operation_lock.locked():
                    yield event.plain_result(
                        "桌面操作仍在执行，请等待完成，或使用 /winmcp stop 停止服务。"
                    )
                    return
                async with self._operation_lock:
                    if self._owner is not None:
                        await self._reset_dsh_program()
                    self._owner = None
            elif action != "status":
                yield event.plain_result(
                    "用法：/winmcp status|start|stop|restart|release|runtime <dsh|windows-mcp>"
                )
                return
            state = (
                "已停止"
                if not self._enabled
                else "已暂停"
                if self._paused
                else "运行中"
            )
            owner = (
                "空闲"
                if self._owner is None
                else "当前会话"
                if self._owner == (event.unified_msg_origin, str(event.get_sender_id()))
                else "其他会话"
            )
            configured = self._configured_runtime()
            active = self._active_runtime or self._effective_runtime()
            runtime_text = (
                active
                if active == configured
                else f"{active}（runtime 配置：{configured}）"
            )
            yield event.plain_result(
                f"Computer Use：{state}\n"
                f"运行时：{runtime_text}\n"
                f"桌面归属：{owner}\n"
                f"工具数量：{len(self._tools)}"
            )
        except Exception as exc:
            self.logger.error("Computer Use command failed: %s", exc)
            yield event.plain_result(f"Computer Use 操作失败：{exc}")

    async def terminate(self) -> None:
        """Revoke retained tools before disconnecting and stopping the child process."""
        self._enabled = False
        self._paused = True
        self._generation += 1
        async with self._lifecycle_lock:
            registered = {id(tool) for tool in self._tools}
            manager = self.context.get_llm_tool_manager()
            manager.func_list = [
                tool for tool in manager.func_list if id(tool) not in registered
            ]
            self._tools = []
            client, self._client = self._client, None
            if client is not None:
                await client.cleanup()
            self._owner = None
            self._active_runtime = None
            self.logger.info("Computer Use stopped; desktop tools revoked.")


# Backward-compatible aliases for the single-runtime plugin names.
WindowsDesktopTool = CuaTool
WindowsMCPPlugin = ComputerUsePlugin
