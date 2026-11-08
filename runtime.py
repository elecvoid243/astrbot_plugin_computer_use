"""Build an isolated stdio configuration without importing desktop dependencies."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

SERVER_NAME = "astrbot_plugin_computer_use"


def build_mcp_config(
    plugin_dir: Path, data_dir: Path, settings: dict[str, Any]
) -> dict[str, Any]:
    """Resolve the bundled interpreter and prepare persistent runtime directories.

    Args:
        plugin_dir: Installed plugin directory containing runtime/python.
        data_dir: AstrBot-managed plugin data directory.
        settings: Optional python_path setting for a separately prepared runtime.

    Returns:
        Stdio configuration accepted by AstrBot's MCP client.

    Raises:
        RuntimeError: The service is not running on Windows 10 or newer.
        FileNotFoundError: The private interpreter or entry script is missing.
        ValueError: The interpreter setting is invalid or points to AstrBot.
        OSError: Runtime directories cannot be created.
    """
    if sys.platform != "win32" or sys.getwindowsversion().major < 10:
        raise RuntimeError(
            "The bundled Windows-MCP service requires Windows 10/11 x64."
        )
    plugin_dir, data_dir = Path(plugin_dir).resolve(), Path(data_dir).resolve()
    configured = settings.get("python_path", "")
    if not isinstance(configured, str):
        raise ValueError("python_path must be a path string.")
    python = (
        Path(configured.strip()).expanduser()
        if configured.strip()
        else plugin_dir / "runtime/python/python.exe"
    )
    if not python.is_absolute():
        python = plugin_dir / python
    python = python.resolve()
    if not python.is_file():
        raise FileNotFoundError(
            "The private Python runtime is missing. Install the win-x64 offline ZIP."
        )
    if python == Path(sys.executable).resolve():
        raise ValueError(
            "Windows-MCP must use a separate Python environment from AstrBot."
        )
    entry = plugin_dir / "mcp_entry.py"
    if not entry.is_file():
        raise FileNotFoundError(f"Missing Windows-MCP entry script: {entry}")
    data_dir.mkdir(parents=True, exist_ok=True)
    for folder in ("temp", "workspace"):
        (data_dir / folder).mkdir(exist_ok=True)
    return {
        "command": str(python),
        "args": ["-X", "utf8", str(entry), "--data-dir", str(data_dir)],
        "cwd": str(data_dir / "workspace"),
        "env": {
            "PYTHONNOUSERSITE": "1",
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
            "PYTHONPATH": "",
            "PYTHONHOME": "",
            "ANONYMIZED_TELEMETRY": "false",
            "POSTHOG_API_KEY": "",
            "WINDOWS_MCP_WATCHDOG": "false",
            "TEMP": str(data_dir / "temp"),
            "TMP": str(data_dir / "temp"),
        },
    }
