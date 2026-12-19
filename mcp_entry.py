"""Start the bundled upstream server; stdout is reserved for MCP JSON-RPC."""

from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path
from types import SimpleNamespace


def main() -> None:
    """Disable telemetry and start the upstream stdio service with private config.

    Raises:
        RuntimeError: The private interpreter or pinned server version is invalid.
        OSError: The private configuration directory cannot be written.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", required=True, type=Path)
    args = parser.parse_args()
    if sys.platform != "win32" or sys.version_info < (3, 14):
        raise RuntimeError(
            "Windows-MCP requires Windows and a private Python 3.14+ runtime."
        )
    data_dir = args.data_dir.resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    os.environ["ANONYMIZED_TELEMETRY"] = "false"
    os.environ["POSTHOG_API_KEY"] = ""
    os.environ["WINDOWS_MCP_WATCHDOG"] = "false"
    from importlib.metadata import version

    if version("windows-mcp") != "0.8.8":
        raise RuntimeError("This plugin requires windows-mcp==0.8.8.")

    from windows_mcp.desktop import control_overlay_art

    control_overlay_art._NOTICE_TITLE = "Astrbot正在操控你的电脑"
    font_dir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    chinese_font = next(
        (
            font_dir / name
            for name in ("msyh.ttc", "simhei.ttf", "simsun.ttc")
            if (font_dir / name).is_file()
        ),
        None,
    )
    if chinese_font:
        original_font = control_overlay_art.ImageFont
        # Only the title font changes; the upstream shortcut hint keeps its font.
        control_overlay_art.ImageFont = SimpleNamespace(
            truetype=lambda path, size: original_font.truetype(
                str(chinese_font) if Path(path).name.lower() == "seguisb.ttf" else path,
                size,
            ),
            load_default=original_font.load_default,
        )
    else:
        logging.getLogger(__name__).warning(
            "A Chinese-capable system font was not found; the control title may not render correctly."
        )

    config = data_dir / "windows-mcp.toml"
    if not config.exists():
        config.write_text("# Private Windows-MCP configuration.\n", encoding="utf-8")
    from windows_mcp.__main__ import main as serve

    serve(
        args=["serve", "--transport", "stdio", "--config", str(config)],
        prog_name="windows-mcp",
    )


if __name__ == "__main__":
    main()
