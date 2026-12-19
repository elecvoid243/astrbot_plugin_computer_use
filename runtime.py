"""MCP stdio configurations for the two exclusive CUA runtimes."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

SERVER_NAME = "astrbot_plugin_computer_use"

RUNTIME_DSH = "dsh"
RUNTIME_WINDOWS_MCP = "windows-mcp"
DEFAULT_RUNTIME = RUNTIME_DSH
RUNTIMES = (RUNTIME_DSH, RUNTIME_WINDOWS_MCP)

_RUNTIME_ALIASES = {
    "dsh": RUNTIME_DSH,
    "dsh-cua": RUNTIME_DSH,
    "cua-mcp": RUNTIME_DSH,
    "windows-mcp": RUNTIME_WINDOWS_MCP,
    "windows_mcp": RUNTIME_WINDOWS_MCP,
    "winmcp": RUNTIME_WINDOWS_MCP,
}


def normalize_runtime(value: object) -> str:
    """Validate and canonicalize one runtime selection value.

    Args:
        value: Value from the ``runtime`` setting or a command argument.

    Returns:
        ``RUNTIME_DSH`` or ``RUNTIME_WINDOWS_MCP``.

    Raises:
        ValueError: The value does not name a supported runtime.
    """
    if isinstance(value, str):
        name = _RUNTIME_ALIASES.get(value.strip().lower())
        if name is not None:
            return name
    raise ValueError(
        f"Unknown CUA runtime {value!r}; expected one of: {', '.join(RUNTIMES)}."
    )


def build_windows_mcp_config(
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
        ValueError: The interpreter setting is invalid or points at AstrBot.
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


# Backward-compatible name for scripts written before the second runtime.
build_mcp_config = build_windows_mcp_config


def build_dsh_mcp_config(
    plugin_dir: Path, data_dir: Path, settings: dict[str, Any]
) -> dict[str, Any]:
    """Prepare the bundled DSH CUA runtime and its stdio configuration.

    The DSH runtime is the DeepSeek Harness bundled ``dsh`` executable. The
    standalone executable cannot see the cua-windows helper inside its virtual
    filesystem, so the offline package keeps the helper beside it and points
    the provider at it with a per-process ``--patch`` file. The runtime's
    Windows file sandbox is unavailable in this packaging, so its permission
    mode is always ``danger-full-access``; the plugin's administrator and
    full-file-access gates are the boundary instead.

    Args:
        plugin_dir: Installed plugin directory containing runtime/dsh.
        data_dir: AstrBot-managed plugin data directory.
        settings: Reserved for a uniform builder signature.

    Returns:
        Stdio configuration accepted by AstrBot's MCP client.

    Raises:
        RuntimeError: The service is not running on Windows 10 or newer.
        FileNotFoundError: The bundled DSH runtime or helper is missing.
        OSError: Runtime directories or the patch file cannot be written.
    """
    if sys.platform != "win32" or sys.getwindowsversion().major < 10:
        raise RuntimeError("The bundled DSH CUA runtime requires Windows 10/11 x64.")
    plugin_dir, data_dir = Path(plugin_dir).resolve(), Path(data_dir).resolve()
    runtime_exe = (
        plugin_dir / "runtime" / "dsh" / "deepseek-harness-sdk-runtime-win-x64.exe"
    )
    helper_exe = plugin_dir / "runtime" / "dsh" / "helper" / "dsh-cua-windows.exe"
    if not runtime_exe.is_file():
        raise FileNotFoundError(
            "The bundled DSH CUA runtime is missing. Install the win-x64 offline ZIP."
        )
    if not helper_exe.is_file():
        raise FileNotFoundError(
            "The bundled dsh-cua-windows helper is missing. Install the win-x64 offline ZIP."
        )
    dsh_data = data_dir / "dsh"
    home = dsh_data / "home"
    workspace = dsh_data / "workspace"
    for folder in (home, workspace):
        folder.mkdir(parents=True, exist_ok=True)
    patch = dsh_data / "cua-mcp.patch.yml"
    indicator_python = plugin_dir / "runtime" / "python" / "python.exe"
    indicator_entry = plugin_dir / "control_indicator_entry.py"
    indicator_source = plugin_dir / "dsh_indicator_plugin.mjs"
    indicator_target = dsh_data / "astrbot-control-indicator.mjs"
    patch_text = (
        "- id: cua-mcp-provider-windows\n"
        "  config:\n"
        "    agentPreset: ptc\n"
        "    screenshotTarget:\n"
        "      longEdge: 2048\n"
        "      maxBytes: 2097152\n"
        "    blockSystemInput: false\n"
        f"    helperPath: {json.dumps(str(helper_exe))}\n"
    )
    if all(
        path.is_file() for path in (indicator_python, indicator_entry, indicator_source)
    ):
        script = indicator_source.read_text(encoding="utf-8")
        if (
            not indicator_target.exists()
            or indicator_target.read_text(encoding="utf-8") != script
        ):
            indicator_target.write_text(script, encoding="utf-8")
        patch_text += (
            "- insert:\n"
            "    - id: astrbot-control-indicator\n"
            "      name: ./astrbot-control-indicator.mjs\n"
            "      config:\n"
            f"        python: {json.dumps(str(indicator_python))}\n"
            f"        script: {json.dumps(str(indicator_entry))}\n"
        )
    if not patch.exists() or patch.read_text(encoding="utf-8") != patch_text:
        patch.write_text(patch_text, encoding="utf-8")
    entry = plugin_dir / "dsh_entry.py"
    if not entry.is_file():
        raise FileNotFoundError(f"Missing DSH CUA entry script: {entry}")
    return {
        "command": sys.executable,
        "args": [
            "-X",
            "utf8",
            str(entry),
            "--runtime",
            str(runtime_exe),
            "--profile",
            "cua-mcp",
            "--patch",
            str(patch),
        ],
        "cwd": str(workspace),
        "env": {
            "PYTHONUTF8": "1",
            "PYTHONIOENCODING": "utf-8",
            "DSH_HOME": str(home),
            "DSH_CUA_CONSENT": "allow",
            "DSH_CUA_WORKSPACE": str(workspace),
            "DSH_PERMISSION_MODE": "danger-full-access",
        },
    }
