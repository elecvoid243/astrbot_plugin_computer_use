"""Expose Windows-MCP through AstrBot without changing its Python environment."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from pathlib import Path
from typing import Any

from astrbot.api.event import AstrMessageEvent, filter
from astrbot.api.star import Context, Star, StarTools
from astrbot.core.agent.mcp_client import MCPClient, MCPTool

from .access import FULL_ACCESS, config_of, effective_mode
from .runtime import SERVER_NAME, build_mcp_config

TOOL_NAME_PREFIX = "winmcp_"


class WindowsDesktopTool(MCPTool):
    """Enforce administrator, full-access and ownership rules on every call."""

    def __init__(self, tool: Any, plugin: WindowsMCPPlugin) -> None:
        """Retain the upstream schema and bind this activation's MCP connection.

        Args:
            tool: Tool discovered from the bundled Windows-MCP service.
            plugin: Plugin owning this connection and the shared desktop.
        """
        super().__init__(tool, plugin._client, SERVER_NAME)
        self.name = f"{TOOL_NAME_PREFIX}{self.name}"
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
            RuntimeError: The desktop is stopped, paused, busy, or disconnected.
            asyncio.CancelledError: The caller cancels an in-flight operation.
        """
        event = getattr(context.context, "event", None)
        if event is None or not event.is_admin():
            raise PermissionError(
                "Windows desktop tools require an AstrBot administrator."
            )
        origin = getattr(event, "unified_msg_origin", "")
        sender = event.get_sender_id()
        if not isinstance(origin, str) or not origin.strip() or not sender:
            raise PermissionError(
                "Windows desktop tools require a trusted chat identity."
            )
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
                "Windows desktop tools require full file access mode; this "
                f"conversation is in '{mode}' mode. Switch the conversation's "
                "file access mode to full access to use the desktop."
            )
        plugin = self.plugin
        owner = (origin, str(sender))
        async with plugin._operation_lock:
            if not plugin._enabled or self.generation != plugin._generation:
                raise RuntimeError("Windows-MCP is stopped. Use /winmcp start.")
            if plugin._paused:
                raise RuntimeError(
                    "Windows-MCP is paused after an uncertain result. Use /winmcp restart."
                )
            if plugin._owner is not None and plugin._owner != owner:
                raise RuntimeError(
                    "Another chat owns the desktop. An administrator must use /winmcp release first."
                )
            session = self.mcp_client.session
            if session is None:
                raise RuntimeError("Windows-MCP disconnected. Use /winmcp restart.")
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
                    "Windows-MCP result is uncertain; no automatic retry was performed. "
                    "Inspect the desktop, then use /winmcp restart."
                ) from exc


class WindowsMCPPlugin(Star):
    """Own the private process, discovered tools, and exclusive desktop lease."""

    def __init__(self, context: Context, config: dict[str, Any] | None = None) -> None:
        """Prepare plugin state without starting the desktop service.

        Args:
            context: AstrBot plugin context.
            config: Optional interpreter path and startup/call timeouts.
        """
        super().__init__(context)
        self._settings = config if config is not None else {}
        self._client: MCPClient | None = None
        self._tools: list[WindowsDesktopTool] = []
        self._lifecycle_lock = asyncio.Lock()
        self._operation_lock = asyncio.Lock()
        self._enabled = False
        self._paused = False
        self._owner: tuple[str, str] | None = None
        self._generation = 0
        self._tool_timeout = 60.0

    async def initialize(self) -> None:
        """Start the bundled service and publish only administrator-guarded tools.

        Raises:
            ValueError: A setting is invalid or the runtime is not independent.
            FileNotFoundError: The bundled interpreter is missing.
            RuntimeError: Windows is unsupported or a tool name is already in use.
            Exception: MCP initialization fails or exceeds the startup timeout.
        """
        generation = self._generation
        async with self._lifecycle_lock:
            if self._enabled or generation != self._generation:
                return
            config = build_mcp_config(
                Path(__file__).resolve().parent,
                StarTools.get_data_dir(SERVER_NAME),
                self._settings,
            )
            startup_timeout = float(self._settings.get("startup_timeout", 90))
            self._tool_timeout = float(self._settings.get("tool_timeout", 60))
            if not 1 <= startup_timeout <= 300 or not 1 <= self._tool_timeout <= 300:
                raise ValueError("Timeouts must be between 1 and 300 seconds.")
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
                tools = [WindowsDesktopTool(tool, self) for tool in client.tools]
                if not tools:
                    raise RuntimeError("Windows-MCP returned no tools.")
                manager = self.context.get_llm_tool_manager()
                existing = {tool.name for tool in manager.func_list}
                if any(tool.name in existing for tool in tools):
                    raise RuntimeError(
                        f"A {TOOL_NAME_PREFIX} tool name is already registered."
                    )
                self._tools = tools
                self.context.add_llm_tools(*tools)
                self._owner = None
                self._paused = False
                self._enabled = True
                self.logger.info(
                    "Windows-MCP started with %d administrator-only tools.", len(tools)
                )
            except BaseException:
                registered = {id(tool) for tool in self._tools}
                manager = self.context.get_llm_tool_manager()
                manager.func_list = [
                    tool for tool in manager.func_list if id(tool) not in registered
                ]
                self._tools = []
                self._client = None
                await client.cleanup()
                raise

    @filter.on_llm_request()
    async def gate_desktop_tools(self, event: AstrMessageEvent, req: Any) -> None:
        """Withhold desktop tools from the model unless the chat has full access.

        Only the model-visible tool set is filtered; the registered tools stay
        in the manager so the next turn re-evaluates the conversation's mode.
        Copies retained by a running Agent are still rejected at call time.

        Args:
            event: Trusted event of the conversation owning this request.
            req: Provider request whose ``func_tool`` is about to be sent.
        """
        tool_set = getattr(req, "func_tool", None)
        tools = list(getattr(tool_set, "tools", None) or ())
        targets = [
            tool.name
            for tool in tools
            if str(getattr(tool, "name", "")).startswith(TOOL_NAME_PREFIX)
        ]
        if not targets:
            return
        umo = str(getattr(event, "unified_msg_origin", "") or "")
        mode = await effective_mode(umo, config_of(self.context, umo))
        if mode == FULL_ACCESS:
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
            "Windows-MCP withheld %d desktop tool(s): %s is in %s file access mode.",
            len(targets),
            umo,
            mode,
        )

    @filter.command("winmcp")
    @filter.permission_type(filter.PermissionType.ADMIN)
    async def control(self, event: AstrMessageEvent, action: str = "status"):
        """Inspect, start, stop, restart, or release the desktop service.

        Args:
            event: Trusted administrator command event.
            action: One of status, start, stop, restart, or release.

        Yields:
            A command response describing the resulting service state.
        """
        if not event.is_admin():
            yield event.plain_result("仅 AstrBot 管理员可以管理 Windows-MCP。")
            return
        try:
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
                self._owner = None
            elif action != "status":
                yield event.plain_result(
                    "用法：/winmcp status|start|stop|restart|release"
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
            yield event.plain_result(
                f"Windows-MCP：{state}\n桌面归属：{owner}\n工具数量：{len(self._tools)}"
            )
        except Exception as exc:
            self.logger.error("Windows-MCP command failed: %s", exc)
            yield event.plain_result(f"Windows-MCP 操作失败：{exc}")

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
            self.logger.info("Windows-MCP stopped; desktop tools revoked.")
