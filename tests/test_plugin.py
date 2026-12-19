"""Exercise authorization, desktop ownership, and plugin lifecycle boundaries."""

from __future__ import annotations

import asyncio
import importlib.util
import logging
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

ROOT = Path(__file__).resolve().parents[1]


class ToolSetStub:
    """Minimal model-visible tool set surface used by the injection gate."""

    def __init__(self, names):
        """Store tools by name so removal can be observed."""
        self.tools = [SimpleNamespace(name=name) for name in names]

    def names(self):
        """Return the remaining tool names in order."""
        return [tool.name for tool in self.tools]

    def remove_tool(self, name):
        """Drop one tool by name, like ``ToolSet.remove_tool``."""
        self.tools = [tool for tool in self.tools if tool.name != name]


class PluginTest(unittest.IsolatedAsyncioTestCase):
    """Load the plugin against the documented AstrBot adapter contracts."""

    async def asyncSetUp(self):
        """Create an isolated plugin instance and instrumented MCP session."""
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        modules = {
            name: types.ModuleType(name)
            for name in (
                "astrbot",
                "astrbot.api",
                "astrbot.api.event",
                "astrbot.api.star",
                "astrbot.core",
                "astrbot.core.agent",
                "astrbot.core.agent.mcp_client",
                "astrbot.core.tools",
                "astrbot.core.tools.fs_access",
                "windows_plugin_test",
            )
        }
        modules["windows_plugin_test"].__path__ = [str(ROOT)]

        class Star:
            def __init__(self, context):
                self.context = context
                self.logger = logging.getLogger("windows-mcp-test")

        class MCPTool:
            def __init__(self, tool, client, server):
                self.name = tool.name
                self.mcp_tool, self.mcp_client, self.mcp_server_name = (
                    tool,
                    client,
                    server,
                )

        self.session = SimpleNamespace(
            call_tool=AsyncMock(return_value="original result")
        )
        self.file_access_modes = {}
        self.fs_access = SimpleNamespace(
            FileAccessMode=SimpleNamespace(
                FULL="full", WORKSPACE="workspace", READONLY="readonly"
            ),
            resolve_default=lambda cfg: cfg.get("provider_settings", {}).get(
                "file_access_default_mode", "full"
            ),
            load_mode_for_umo=AsyncMock(return_value=None),
            get_mode_for_umo=lambda umo, default="full": self.file_access_modes.get(
                umo, default
            ),
        )
        modules["astrbot.core.tools"].fs_access = self.fs_access
        modules["astrbot.core.tools.fs_access"] = self.fs_access
        self.client = SimpleNamespace(
            session=self.session,
            tools=[SimpleNamespace(name="Screenshot"), SimpleNamespace(name="Type")],
            connect_to_server=AsyncMock(),
            list_tools_and_save=AsyncMock(),
            cleanup=AsyncMock(),
        )
        modules["astrbot.core.agent.mcp_client"].MCPTool = MCPTool
        modules["astrbot.core.agent.mcp_client"].MCPClient = lambda: self.client
        modules["astrbot.api.star"].Star = Star
        modules["astrbot.api.star"].Context = object
        modules["astrbot.api.star"].StarTools = SimpleNamespace(
            get_data_dir=lambda _: Path(self.temporary.name)
        )
        modules["astrbot.api.event"].AstrMessageEvent = object
        modules["astrbot.api.event"].filter = SimpleNamespace(
            command=lambda _: lambda fn: fn,
            permission_type=lambda _: lambda fn: fn,
            on_llm_request=lambda: lambda fn: fn,
            PermissionType=SimpleNamespace(ADMIN="admin"),
        )
        self.module_patch = patch.dict(sys.modules, modules)
        self.module_patch.start()
        self.addCleanup(self.module_patch.stop)
        spec = importlib.util.spec_from_file_location(
            "windows_plugin_test.main", ROOT / "main.py"
        )
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)
        self.access = importlib.import_module("windows_plugin_test.access")
        self.manager = SimpleNamespace(func_list=[])
        self.configs = {}
        self.context = SimpleNamespace(
            get_llm_tool_manager=lambda: self.manager,
            add_llm_tools=lambda *tools: self.manager.func_list.extend(tools),
            get_config=lambda umo=None: self.configs.get(umo, {}),
        )
        self.plugin = self.module.ComputerUsePlugin(
            self.context, {"runtime": "windows-mcp"}
        )
        self.windows_config_patch = patch.object(
            self.module,
            "build_windows_mcp_config",
            return_value={"command": "private-python"},
        )
        self.windows_config_patch.start()
        self.addCleanup(self.windows_config_patch.stop)
        self.dsh_config_patch = patch.object(
            self.module,
            "build_dsh_mcp_config",
            return_value={"command": "private-dsh"},
        )
        self.dsh_config_patch.start()
        self.addCleanup(self.dsh_config_patch.stop)

    def call_context(self, origin="chat-a", sender="admin-a", admin=True):
        """Construct trusted event metadata independent of model arguments.

        Args:
            origin: Trusted conversation identifier.
            sender: Trusted sender identifier.
            admin: Whether the caller is an AstrBot administrator.

        Returns:
            A minimal AstrBot tool context.
        """
        return SimpleNamespace(
            context=SimpleNamespace(
                event=SimpleNamespace(
                    unified_msg_origin=origin,
                    get_sender_id=lambda: sender,
                    is_admin=lambda: admin,
                ),
                context=SimpleNamespace(
                    get_config=lambda umo=None: self.configs.get(umo, {})
                ),
            ),
            tool_call_timeout=12,
        )

    async def test_discovery_preserves_results_and_upstream_arguments(self):
        """Keep screenshots and action schemas on the original MCP path."""
        await self.plugin.initialize()
        tool = self.manager.func_list[0]
        self.assertEqual(tool.name, "winmcp_Screenshot")
        result = await tool.call(self.call_context(), region=[0, 0, 100, 100])
        self.assertEqual(result, "original result")
        self.assertEqual(self.session.call_tool.await_args.kwargs["name"], "Screenshot")
        self.assertEqual(
            self.session.call_tool.await_args.kwargs["arguments"],
            {"region": [0, 0, 100, 100]},
        )
        self.assertEqual(
            self.session.call_tool.await_args.kwargs[
                "read_timeout_seconds"
            ].total_seconds(),
            12,
        )

    async def test_member_is_rejected_before_claiming_desktop(self):
        """Enforce admin access even if AstrBot marks this tool as member-accessible."""
        await self.plugin.initialize()
        with self.assertRaises(PermissionError):
            await self.manager.func_list[0].call(self.call_context(admin=False))
        self.session.call_tool.assert_not_awaited()
        self.assertIsNone(self.plugin._owner)

    async def test_other_chat_and_other_admin_cannot_interleave(self):
        """Retain desktop ownership across calls and shared-group senders."""
        await self.plugin.initialize()
        tool = self.manager.func_list[0]
        await tool.call(self.call_context())
        for other in (
            self.call_context(origin="chat-b"),
            self.call_context(sender="admin-b"),
        ):
            with self.assertRaisesRegex(RuntimeError, "Another chat"):
                await tool.call(other)
        self.assertEqual(self.session.call_tool.await_count, 1)

    async def test_stop_revokes_retained_tools_and_preserves_unrelated_tools(self):
        """Disable tools already retained in a running Agent's tool set."""
        unrelated = SimpleNamespace(name="unrelated")
        self.manager.func_list.append(unrelated)
        await self.plugin.initialize()
        retained = self.plugin._tools[0]
        await self.plugin.terminate()
        with self.assertRaisesRegex(RuntimeError, "stopped"):
            await retained.call(self.call_context())
        self.assertEqual(self.manager.func_list, [unrelated])
        self.client.cleanup.assert_awaited_once()

    async def test_failed_action_is_never_automatically_replayed(self):
        """A lost response pauses the desktop instead of typing twice."""
        await self.plugin.initialize()
        tool = self.manager.func_list[1]
        self.session.call_tool.side_effect = TimeoutError("response lost")
        with self.assertRaisesRegex(RuntimeError, "uncertain"):
            await tool.call(self.call_context(), text="one input")
        with self.assertRaisesRegex(RuntimeError, "paused"):
            await tool.call(self.call_context(), text="one input")
        self.assertEqual(self.session.call_tool.await_count, 1)

    async def test_operations_are_serialized(self):
        """Do not dispatch a second desktop operation before the first returns."""
        await self.plugin.initialize()
        entered, release = asyncio.Event(), asyncio.Event()

        async def delayed_call(**kwargs):
            """Hold the first request while another call attempts admission."""
            entered.set()
            await release.wait()
            return "done"

        self.session.call_tool.side_effect = delayed_call
        tool = self.manager.func_list[0]
        first = asyncio.create_task(tool.call(self.call_context()))
        await entered.wait()
        second = asyncio.create_task(tool.call(self.call_context()))
        await asyncio.sleep(0)
        self.assertEqual(self.session.call_tool.await_count, 1)
        release.set()
        await asyncio.gather(first, second)
        self.assertEqual(self.session.call_tool.await_count, 2)

    async def test_initialization_failure_cleans_up_without_publishing_tools(self):
        """Leave no half-registered tools after a failed MCP handshake."""
        self.client.connect_to_server.side_effect = RuntimeError("startup failed")
        with self.assertRaisesRegex(RuntimeError, "startup failed"):
            await self.plugin.initialize()
        self.assertEqual(self.manager.func_list, [])
        self.client.cleanup.assert_awaited_once()

    async def test_stop_during_initialization_never_publishes_tools(self):
        """A disable request overtaking startup invalidates that activation."""
        entered, release = asyncio.Event(), asyncio.Event()

        async def delayed_connect(*args):
            """Hold initialization until the stop request has been submitted."""
            entered.set()
            await release.wait()

        self.client.connect_to_server.side_effect = delayed_connect
        start = asyncio.create_task(self.plugin.initialize())
        await entered.wait()
        stop = asyncio.create_task(self.plugin.terminate())
        await asyncio.sleep(0)
        release.set()
        await asyncio.gather(start, stop)
        self.assertFalse(self.plugin._enabled)
        self.assertEqual(self.manager.func_list, [])
        self.assertIsNone(self.plugin._client)

    async def test_restart_invalidates_previous_generation(self):
        """Old tools cannot attach to a newly started desktop service."""
        await self.plugin.initialize()
        old = self.manager.func_list[0]
        await self.plugin.terminate()
        await self.plugin.initialize()
        with self.assertRaisesRegex(RuntimeError, "stopped"):
            await old.call(self.call_context())
        await self.manager.func_list[0].call(self.call_context())

    async def test_cancelled_operation_pauses_future_input(self):
        """Cancellation leaves no automatic path to submit more input."""
        await self.plugin.initialize()
        entered = asyncio.Event()

        async def pending_call(**kwargs):
            """Hold an operation until its caller is cancelled."""
            entered.set()
            await asyncio.Event().wait()

        self.session.call_tool.side_effect = pending_call
        tool = self.manager.func_list[0]
        operation = asyncio.create_task(tool.call(self.call_context()))
        await entered.wait()
        operation.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await operation
        with self.assertRaisesRegex(RuntimeError, "paused"):
            await tool.call(self.call_context())
        self.assertEqual(self.session.call_tool.await_count, 1)

    async def test_old_failed_operation_cannot_pause_new_activation(self):
        """A late failure from an old process cannot affect a restarted service."""
        await self.plugin.initialize()
        entered, release = asyncio.Event(), asyncio.Event()

        async def delayed_failure(**kwargs):
            """Deliver a connection failure after a new activation starts."""
            entered.set()
            await release.wait()
            raise ConnectionError("old process exited")

        self.session.call_tool.side_effect = delayed_failure
        old = asyncio.create_task(self.manager.func_list[0].call(self.call_context()))
        await entered.wait()
        await self.plugin.terminate()
        await self.plugin.initialize()
        release.set()
        with self.assertRaisesRegex(RuntimeError, "uncertain"):
            await old
        self.assertTrue(self.plugin._enabled)
        self.assertFalse(self.plugin._paused)

    async def test_retained_tools_require_full_file_access(self):
        """A mode switch after injection still blocks every desktop call."""
        await self.plugin.initialize()
        tool = self.manager.func_list[0]
        for mode in ("workspace", "readonly"):
            self.file_access_modes["chat-a"] = mode
            with self.assertRaisesRegex(PermissionError, "full file access mode"):
                await tool.call(self.call_context())
        self.session.call_tool.assert_not_awaited()
        self.assertIsNone(self.plugin._owner)

    async def test_llm_request_withholds_tools_outside_full_access(self):
        """Keep desktop tools out of the schema while the chat is restricted."""
        await self.plugin.initialize()
        self.file_access_modes["chat-a"] = "readonly"
        req = SimpleNamespace(func_tool=ToolSetStub(["winmcp_Screenshot", "other"]))
        await self.plugin.gate_desktop_tools(
            SimpleNamespace(unified_msg_origin="chat-a"), req
        )
        self.assertEqual(req.func_tool.names(), ["other"])
        self.assertIn(
            "winmcp_Screenshot", [tool.name for tool in self.manager.func_list]
        )

    async def test_llm_request_keeps_tools_in_full_access(self):
        """Full access keeps the discovered desktop tools model-visible."""
        await self.plugin.initialize()
        self.file_access_modes["chat-a"] = "full"
        req = SimpleNamespace(func_tool=ToolSetStub(["winmcp_Screenshot"]))
        await self.plugin.gate_desktop_tools(
            SimpleNamespace(unified_msg_origin="chat-a"), req
        )
        self.assertEqual(req.func_tool.names(), ["winmcp_Screenshot"])

    async def test_configured_default_mode_gates_without_an_override(self):
        """A restricted conversation default applies when no override is set."""
        await self.plugin.initialize()
        self.configs["chat-a"] = {
            "provider_settings": {"file_access_default_mode": "workspace"}
        }
        req = SimpleNamespace(func_tool=ToolSetStub(["winmcp_Screenshot"]))
        await self.plugin.gate_desktop_tools(
            SimpleNamespace(unified_msg_origin="chat-a"), req
        )
        self.assertEqual(req.func_tool.names(), [])
        with self.assertRaisesRegex(PermissionError, "'workspace'"):
            await self.plugin._tools[0].call(self.call_context())

    async def test_core_without_file_access_modes_keeps_previous_behaviour(self):
        """An older core has no mode to gate on; do not brick the plugin."""
        await self.plugin.initialize()
        with patch.object(self.access, "fs_access", None):
            result = await self.manager.func_list[0].call(self.call_context())
        self.assertEqual(result, "original result")

    async def test_default_runtime_is_dsh_with_unprefixed_tool_names(self):
        """Missing runtime setting selects DSH CUA and keeps its tool names."""
        self.client.tools = [
            SimpleNamespace(name="cua_get_api_reference"),
            SimpleNamespace(name="cua_run_code"),
            SimpleNamespace(name="cua_reset"),
        ]
        plugin = self.module.ComputerUsePlugin(self.context)
        await plugin.initialize()
        self.assertEqual(plugin._active_runtime, "dsh")
        self.assertEqual(plugin._tool_timeout, 120.0)
        self.assertEqual(
            [tool.name for tool in self.manager.func_list],
            ["cua_get_api_reference", "cua_run_code", "cua_reset"],
        )
        self.assertEqual(
            self.client.connect_to_server.await_args.args[0]["command"],
            "private-dsh",
        )

    async def test_dsh_error_result_does_not_pause_the_runtime(self):
        """A cua_run_code isError result is an ordinary tool result."""
        self.client.tools = [
            SimpleNamespace(name="cua_get_api_reference"),
            SimpleNamespace(name="cua_run_code"),
            SimpleNamespace(name="cua_reset"),
        ]
        plugin = self.module.ComputerUsePlugin(self.context)
        await plugin.initialize()
        self.session.call_tool.return_value = SimpleNamespace(isError=True)
        result = await self.manager.func_list[1].call(
            self.call_context(), code="throw new Error('x')", description="x"
        )
        self.assertTrue(result.isError)
        self.assertFalse(plugin._paused)

    async def test_dsh_release_resets_retained_program_state(self):
        """Releasing desktop ownership clears the DSH program environment."""
        self.client.tools = [
            SimpleNamespace(name="cua_get_api_reference"),
            SimpleNamespace(name="cua_run_code"),
            SimpleNamespace(name="cua_reset"),
        ]
        plugin = self.module.ComputerUsePlugin(self.context)
        await plugin.initialize()
        await self.manager.func_list[1].call(
            self.call_context(), code="inspect(1)", description="x"
        )
        self.session.call_tool.reset_mock()
        event = SimpleNamespace(
            is_admin=lambda: True,
            unified_msg_origin="chat-a",
            get_sender_id=lambda: "admin-a",
            plain_result=lambda text: text,
        )
        messages = [message async for message in plugin.control(event, "release")]
        self.assertEqual(self.session.call_tool.await_args.kwargs["name"], "cua_reset")
        self.assertIsNone(plugin._owner)
        self.assertTrue(messages)

    async def test_dsh_reminder_is_added_to_full_access_system_prompt(self):
        """The model is told to read the cua API reference before using cua_run_code."""
        self.client.tools = [
            SimpleNamespace(name="cua_get_api_reference"),
            SimpleNamespace(name="cua_run_code"),
            SimpleNamespace(name="cua_reset"),
        ]
        plugin = self.module.ComputerUsePlugin(self.context)
        await plugin.initialize()
        req = SimpleNamespace(
            func_tool=ToolSetStub(
                ["cua_get_api_reference", "cua_run_code", "cua_reset"]
            ),
            system_prompt="base",
        )
        await plugin.gate_desktop_tools(
            SimpleNamespace(unified_msg_origin="chat-a"), req
        )
        self.assertIn("cua_get_api_reference", req.system_prompt)
        self.assertEqual(
            req.func_tool.names(),
            ["cua_get_api_reference", "cua_run_code", "cua_reset"],
        )
        req.system_prompt = "cua_get_api_reference already"
        await plugin.gate_desktop_tools(
            SimpleNamespace(unified_msg_origin="chat-a"), req
        )
        self.assertEqual(req.system_prompt, "cua_get_api_reference already")

    async def test_runtime_switch_is_process_local_and_removes_old_tools(self):
        """The admin runtime command swaps tools without writing configuration."""
        await self.plugin.initialize()
        self.assertEqual(self.plugin._tool_timeout, 60.0)
        self.client.tools = [
            SimpleNamespace(name="cua_get_api_reference"),
            SimpleNamespace(name="cua_run_code"),
            SimpleNamespace(name="cua_reset"),
        ]
        event = SimpleNamespace(
            is_admin=lambda: True,
            unified_msg_origin="chat-a",
            get_sender_id=lambda: "admin-a",
            plain_result=lambda text: text,
        )
        messages = [
            message async for message in self.plugin.control(event, "runtime", "dsh")
        ]
        self.assertEqual(self.plugin._active_runtime, "dsh")
        self.assertEqual(self.plugin._runtime_override, "dsh")
        self.assertEqual(
            [tool.name for tool in self.manager.func_list],
            ["cua_get_api_reference", "cua_run_code", "cua_reset"],
        )
        self.assertIn("已切换到 dsh", messages[0])

        self.client.tools = [
            SimpleNamespace(name="Screenshot"),
            SimpleNamespace(name="Type"),
        ]
        messages = [
            message
            async for message in self.plugin.control(event, "runtime", "windows-mcp")
        ]
        self.assertEqual(self.plugin._active_runtime, "windows-mcp")
        self.assertIsNone(self.plugin._runtime_override)
        self.assertEqual(
            [tool.name for tool in self.manager.func_list],
            ["winmcp_Screenshot", "winmcp_Type"],
        )
        self.assertIn("已切换到 windows-mcp", messages[0])

    def test_runtime_name_normalization(self):
        """The runtime setting accepts the two canonical names and small aliases."""
        self.assertEqual(self.module.normalize_runtime("DSH"), "dsh")
        self.assertEqual(self.module.normalize_runtime("windows-mcp"), "windows-mcp")
        self.assertEqual(self.module.normalize_runtime("winmcp"), "windows-mcp")
        with self.assertRaises(ValueError):
            self.module.normalize_runtime("other")


if __name__ == "__main__":
    unittest.main()
