"""Verify the real bundled MCP over stdio using read-only desktop operations."""

from __future__ import annotations

import argparse
import base64
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from runtime import build_mcp_config  # noqa: E402


def main() -> None:
    """Check legacy MCP initialization, tools, images, and child-process shutdown.

    Raises:
        RuntimeError: A protocol response, desktop capture, or shutdown is invalid.
        TimeoutError: A response does not arrive before the probe deadline.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--plugin-dir", type=Path, default=Path(__file__).resolve().parents[1]
    )
    args = parser.parse_args()
    (args.plugin_dir / ".build").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="smoke-", dir=args.plugin_dir / ".build"
    ) as temporary:
        data_dir = Path(temporary)
        config = build_mcp_config(args.plugin_dir, data_dir, {})
        environment = {**os.environ, **config["env"], "WINDOWS_MCP_DISABLE_FLASH": "1"}
        probe_entry = data_dir / "offline_probe.py"
        probe_entry.write_text(
            "import runpy, socket, sys\n"
            "original_connect = socket.socket.connect\n"
            "original_connect_ex = socket.socket.connect_ex\n"
            "def guarded_connect(self, address):\n"
            "    if isinstance(address, tuple) and address[0] not in ('127.0.0.1', '::1', 'localhost'):\n"
            "        raise OSError('Outbound networking blocked by offline probe')\n"
            "    return original_connect(self, address)\n"
            "def guarded_connect_ex(self, address):\n"
            "    if isinstance(address, tuple) and address[0] not in ('127.0.0.1', '::1', 'localhost'):\n"
            "        raise OSError('Outbound networking blocked by offline probe')\n"
            "    return original_connect_ex(self, address)\n"
            "socket.socket.connect = guarded_connect\n"
            "socket.socket.connect_ex = guarded_connect_ex\n"
            "sys.argv = sys.argv[1:]\n"
            "runpy.run_path(sys.argv[0], run_name='__main__')\n",
            encoding="utf-8",
        )
        with (data_dir / "stderr.log").open("w", encoding="utf-8") as errors:
            process = subprocess.Popen(
                [
                    config["command"],
                    "-X",
                    "utf8",
                    str(probe_entry),
                    *config["args"][2:],
                ],
                cwd=config["cwd"],
                env=environment,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=errors,
                text=True,
                encoding="utf-8",
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            responses: queue.Queue = queue.Queue()

            def read_responses() -> None:
                """Move protocol lines to a queue so requests have bounded waits."""
                for line in process.stdout:
                    responses.put(line)
                responses.put(None)

            reader = threading.Thread(target=read_responses, daemon=True)
            reader.start()
            sequence = 0

            def request(method: str, params: dict) -> dict:
                """Send one request and wait for its matching response.

                Args:
                    method: MCP method to invoke.
                    params: JSON-compatible request parameters.

                Returns:
                    The matching JSON-RPC result object.

                Raises:
                    RuntimeError: The server exits or returns a protocol error.
                    TimeoutError: The request takes longer than 90 seconds.
                """
                nonlocal sequence
                sequence += 1
                payload = {
                    "jsonrpc": "2.0",
                    "id": sequence,
                    "method": method,
                    "params": params,
                }
                process.stdin.write(json.dumps(payload) + "\n")
                process.stdin.flush()
                deadline = time.monotonic() + 90
                while time.monotonic() < deadline:
                    try:
                        line = responses.get(
                            timeout=max(0.1, deadline - time.monotonic())
                        )
                    except queue.Empty as exc:
                        raise TimeoutError(f"Timed out waiting for {method}") from exc
                    if line is None:
                        raise RuntimeError(f"MCP exited during {method}")
                    result = json.loads(line)
                    if result.get("id") != sequence:
                        continue
                    if "error" in result:
                        raise RuntimeError(f"MCP protocol error: {result['error']}")
                    return result["result"]
                raise TimeoutError(f"Timed out waiting for {method}")

            try:
                initialized = request(
                    "initialize",
                    {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {},
                        "clientInfo": {
                            "name": "astrbot-windows-mcp-smoke",
                            "version": "0.1.0",
                        },
                    },
                )
                process.stdin.write(
                    json.dumps(
                        {"jsonrpc": "2.0", "method": "notifications/initialized"}
                    )
                    + "\n"
                )
                process.stdin.flush()
                tools = request("tools/list", {})["tools"]
                names = {tool["name"] for tool in tools}
                required = {
                    "Screenshot",
                    "Snapshot",
                    "Click",
                    "Type",
                    "Scroll",
                    "Shortcut",
                    "ControlStatus",
                }
                if not required <= names:
                    raise RuntimeError(
                        f"Missing tools: {required - names}; available: {sorted(names)}"
                    )
                status = request(
                    "tools/call", {"name": "ControlStatus", "arguments": {}}
                )
                if status.get("isError"):
                    raise RuntimeError(f"ControlStatus failed: {status}")
                screenshot = request(
                    "tools/call",
                    {"name": "Screenshot", "arguments": {"region": [0, 0, 128, 128]}},
                )
                images = [
                    item
                    for item in screenshot.get("content", [])
                    if item.get("type") == "image"
                ]
                if screenshot.get("isError") or not images:
                    raise RuntimeError(f"Screenshot returned no image: {screenshot}")
                for item in images:
                    decoded = base64.b64decode(item["data"], validate=True)
                    if not decoded.startswith((b"\x89PNG", b"\xff\xd8")):
                        raise RuntimeError(
                            "Screenshot is not a valid PNG/JPEG payload."
                        )
                # No keyboard or mouse input is sent by this probe.
                print(
                    json.dumps(
                        {
                            "protocol": initialized.get("protocolVersion"),
                            "tool_count": len(tools),
                            "control_status": "ok",
                            "screenshot_images": len(images),
                            "outbound_python_connections": "blocked",
                            "required_tools": sorted(required),
                        }
                    ),
                    flush=True,
                )
            except BaseException:
                errors.flush()
                print(
                    (data_dir / "stderr.log").read_text(encoding="utf-8"),
                    file=sys.stderr,
                )
                raise
            finally:
                process.stdin.close()
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
                    raise RuntimeError(
                        "The MCP process did not stop after stdin closed."
                    ) from None
                process.stdout.close()
                reader.join(timeout=2)


if __name__ == "__main__":
    main()
