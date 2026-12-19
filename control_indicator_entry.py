"""Run the Windows-MCP control indicator for the DSH CUA runtime.

DSH runs in its own process, so this small helper owns the click-through
indicator windows. The DSH-side event bridge starts this process once and writes
``show``/``hide`` commands to its stdin.

The artwork comes from the bundled Windows-MCP runtime. DSH has no exclusive
mouse/keyboard lease and no takeover hotkey, so the second line names the
runtime instead of showing Windows-MCP's shortcut.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

TITLE = "Astrbot正在操控你的电脑"
SUBTITLE = "DeepSeek Harness CUA"


def _install_notice() -> None:
    """Replace the upstream shortcut notice with the DSH control prompt."""
    from windows_mcp.desktop import control_overlay
    from windows_mcp.desktop import control_overlay_art as art

    art._NOTICE_TITLE = TITLE

    def notice_bitmap(screen_width: int) -> tuple[int, int, bytes] | None:
        """Render the centered two-line notice used while DSH operates."""
        available_width = screen_width - 32
        if available_width < 200:
            return None
        horizontal_padding = 32 if screen_width >= 640 else 20
        font_dir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        title_font = subtitle_font = None
        title_box = subtitle_box = None
        for text_size in range(24, 7, -1):
            try:
                title_font = art.ImageFont.truetype(
                    str(font_dir / "msyhbd.ttc"), text_size + 8
                )
                subtitle_font = art.ImageFont.truetype(
                    str(font_dir / "msyh.ttc"), max(10, text_size - 3)
                )
            except OSError:
                title_font = subtitle_font = art.ImageFont.load_default()
            measure = art.ImageDraw.Draw(art.Image.new("RGBA", (1, 1)))
            title_box = measure.textbbox((0, 0), TITLE, font=title_font)
            subtitle_box = measure.textbbox((0, 0), SUBTITLE, font=subtitle_font)
            title_width = title_box[2] - title_box[0]
            subtitle_width = subtitle_box[2] - subtitle_box[0]
            width = max(title_width, subtitle_width) + 2 * horizontal_padding
            if width <= available_width:
                break
        else:
            return None

        assert title_box is not None and subtitle_box is not None
        title_height = title_box[3] - title_box[1]
        subtitle_height = subtitle_box[3] - subtitle_box[1]
        top = 16
        gap = 6
        height = top + title_height + gap + subtitle_height + 16
        image = art.Image.new("RGBA", (width, height), (8, 42, 88, 0))
        image.putalpha(
            art._notice_panel_mask(width, height).point(
                lambda alpha: round(alpha * 0.8)
            )
        )
        draw = art.ImageDraw.Draw(image)
        draw.text(
            ((width - title_width) // 2 - title_box[0], top - title_box[1]),
            TITLE,
            font=title_font,
            fill=(248, 251, 255, 255),
        )
        subtitle_top = top + title_height + gap
        draw.text(
            (
                (width - subtitle_width) // 2 - subtitle_box[0],
                subtitle_top - subtitle_box[1],
            ),
            SUBTITLE,
            font=subtitle_font,
            fill=(215, 236, 255, 235),
        )
        return width, height, art.premultiplied_bgra(image, 1.0)

    # control_overlay imported the function by value at module import time.
    control_overlay._notice_bitmap = notice_bitmap


def main() -> int:
    """Serve show/hide commands until stdin closes, then remove the windows."""
    try:
        _install_notice()
        from windows_mcp.desktop import control_overlay

        control_overlay.start()
    except Exception as exc:  # pragma: no cover - exercised through subprocesses
        print(f"ERROR {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return 1

    print("READY", flush=True)
    try:
        for raw in sys.stdin:
            command = raw.strip().lower()
            if not command:
                continue
            if command in {"quit", "exit"}:
                break
            if command == "show":
                control_overlay.set_active(True)
                print("SHOWN", flush=True)
            elif command == "hide":
                control_overlay.set_active(False)
                print("HIDDEN", flush=True)
            else:
                print(f"ERROR unknown command: {command}", file=sys.stderr, flush=True)
    except Exception as exc:  # pragma: no cover - exercised through subprocesses
        print(f"ERROR {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return 1
    finally:
        try:
            control_overlay.stop()
        except Exception as exc:  # pragma: no cover - best-effort cleanup
            print(f"ERROR during stop: {exc}", file=sys.stderr, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
