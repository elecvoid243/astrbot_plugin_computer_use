"""Exercise the generated DSH runtime configuration and indicator wiring."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import runtime  # noqa: E402


class RuntimeConfigTest(unittest.TestCase):
    """Keep the bundled runtime configuration and optional assets aligned."""

    @unittest.skipUnless(sys.platform == "win32", "DSH runtime is Windows-only")
    def test_dsh_patch_mounts_and_updates_control_indicator(self):
        """A copied bridge is mounted and refreshed when its source changes."""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plugin = root / "plugin"
            data = root / "data"
            dsh = plugin / "runtime" / "dsh"
            helper = dsh / "helper" / "dsh-cua-windows.exe"
            helper.parent.mkdir(parents=True)
            (dsh / "deepseek-harness-sdk-runtime-win-x64.exe").write_bytes(b"")
            helper.write_bytes(b"")
            python = plugin / "runtime" / "python" / "python.exe"
            python.parent.mkdir(parents=True)
            python.write_bytes(b"")
            (plugin / "dsh_entry.py").write_text("", encoding="utf-8")
            (plugin / "control_indicator_entry.py").write_text(
                "# entry\n", encoding="utf-8"
            )
            source = plugin / "dsh_indicator_plugin.mjs"
            source.write_text("export const name = 'first'\n", encoding="utf-8")

            runtime.build_dsh_mcp_config(plugin, data, {})

            patch = data / "dsh" / "cua-mcp.patch.yml"
            text = patch.read_text(encoding="utf-8")
            self.assertIn("blockSystemInput: false", text)
            self.assertIn("id: astrbot-control-indicator", text)
            self.assertIn("name: ./astrbot-control-indicator.mjs", text)
            self.assertIn(f"python: {json.dumps(str(python))}", text)
            self.assertIn(
                f"script: {json.dumps(str(plugin / 'control_indicator_entry.py'))}",
                text,
            )
            target = data / "dsh" / "astrbot-control-indicator.mjs"
            self.assertEqual(target.read_text(encoding="utf-8"), source.read_text())

            source.write_text("export const name = 'second'\n", encoding="utf-8")
            runtime.build_dsh_mcp_config(plugin, data, {})
            self.assertEqual(target.read_text(encoding="utf-8"), source.read_text())

    @unittest.skipUnless(sys.platform == "win32", "DSH runtime is Windows-only")
    def test_dsh_patch_omits_indicator_without_bundled_python(self):
        """A source install without the private indicator runtime still starts."""
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            plugin = root / "plugin"
            data = root / "data"
            dsh = plugin / "runtime" / "dsh"
            helper = dsh / "helper" / "dsh-cua-windows.exe"
            helper.parent.mkdir(parents=True)
            (dsh / "deepseek-harness-sdk-runtime-win-x64.exe").write_bytes(b"")
            helper.write_bytes(b"")
            (plugin / "dsh_entry.py").write_text("", encoding="utf-8")
            (plugin / "control_indicator_entry.py").write_text(
                "# entry\n", encoding="utf-8"
            )
            (plugin / "dsh_indicator_plugin.mjs").write_text(
                "export const name = 'x'\n", encoding="utf-8"
            )

            runtime.build_dsh_mcp_config(plugin, data, {})

            text = (data / "dsh" / "cua-mcp.patch.yml").read_text(encoding="utf-8")
            self.assertNotIn("astrbot-control-indicator", text)
            self.assertFalse((data / "dsh" / "astrbot-control-indicator.mjs").exists())

    def test_control_indicator_title_matches_windows_mcp(self):
        """Both runtimes use the same user-facing notice."""
        from control_indicator_entry import TITLE

        self.assertEqual(TITLE, "Astrbot正在操控你的电脑")
        self.assertIn(
            'control_overlay_art._NOTICE_TITLE = "Astrbot正在操控你的电脑"',
            (ROOT / "mcp_entry.py").read_text(encoding="utf-8"),
        )


if __name__ == "__main__":
    unittest.main()
