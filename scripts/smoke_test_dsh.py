"""Verify the bundled DSH CUA runtime over stdio with read-only calls."""

from __future__ import annotations

import argparse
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
from runtime import build_dsh_mcp_config  # noqa: E402


def main() -> None:
    """Check DSH MCP initialization, the three tools, and a capability query.

    Raises:
        RuntimeError: A protocol response or capability result is invalid.
        TimeoutError: A response does not arrive before the probe deadline.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--plugin-dir", type=Path, default=Path(__file__).resolve().parents[1]
    )
    args = parser.parse_args()
    (args.plugin_dir / ".build").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix="smoke-dsh-", dir=args.plugin_dir / ".build"
    ) as temporary:
        data_dir = Path(temporary)
        config = build_dsh_mcp_config(args.plugin_dir, data_dir, {})
        environment = {**os.environ, **config["env"]}
        errors_path = data_dir / "stderr.log"
        errors_file = errors_path.open("w", encoding="utf-8")
        process = subprocess.Popen(
            [config["command"], *config["args"]],
            cwd=config["cwd"],
            env=environment,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=errors_file,
            text=True,
            encoding="utf-8",
        )
        responses: queue.Queue = queue.Queue()

        def read_lines() -> None:
            for line in process.stdout:
                responses.put(line)
            responses.put(None)

        threading.Thread(target=read_lines, daemon=True).start()
        sequence = 0

        def request(method: str, params: dict, timeout: float = 120) -> dict:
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
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                try:
                    line = responses.get(timeout=max(0.1, deadline - time.monotonic()))
                except queue.Empty as exc:
                    raise TimeoutError(f"Timed out waiting for {method}") from exc
                if line is None:
                    raise RuntimeError(f"DSH runtime exited during {method}")
                result = json.loads(line)
                if result.get("id") != sequence:
                    continue
                if "error" in result:
                    raise RuntimeError(f"DSH MCP protocol error: {result['error']}")
                return result["result"]
            raise TimeoutError(f"Timed out waiting for {method}")

        try:
            request(
                "initialize",
                {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "astrbot-dsh-cua-smoke", "version": "0.1.0"},
                },
            )
            process.stdin.write(
                json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"})
                + "\n"
            )
            process.stdin.flush()
            tools = request("tools/list", {})["tools"]
            names = {tool["name"] for tool in tools}
            required = {"cua_get_api_reference", "cua_run_code", "cua_reset"}
            if names != required:
                raise RuntimeError(f"Unexpected DSH CUA tools: {sorted(names)}")
            result = request(
                "tools/call",
                {
                    "name": "cua_run_code",
                    "arguments": {
                        "code": "inspect(await cua.getCapabilities())",
                        "description": "read CUA capabilities",
                    },
                },
            )
            if result.get("isError"):
                raise RuntimeError(f"cua_run_code failed: {result}")
            text = "\n".join(
                item.get("text", "")
                for item in result.get("content", [])
                if item.get("type") == "text"
            )
            if "platform: 'windows'" not in text or "systemInput: true" not in text:
                raise RuntimeError(f"Unexpected capabilities result: {text[:500]}")
            print(
                json.dumps(
                    {
                        "tools": sorted(names),
                        "capabilities": "ok",
                        "system_input": "enabled",
                    }
                ),
                flush=True,
            )
        except BaseException:
            errors_file.flush()
            print(
                errors_path.read_text(encoding="utf-8", errors="replace")[-2000:],
                file=sys.stderr,
            )
            raise
        finally:
            errors_file.close()
            process.stdin.close()
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
                raise RuntimeError(
                    "The DSH CUA process did not stop after stdin closed."
                ) from None


if __name__ == "__main__":
    main()
