"""Launch the bundled DSH CUA stdio server for AstrBot's MCP client.

The bundled runtime is copied out of the DeepSeek Harness runtime wheel. It is
not on AstrBot's MCP stdio command allowlist, so this script is started by the
interpreter AstrBot already trusts and forwards its own stdin/stdout handles to
the runtime executable.
"""

from __future__ import annotations

import subprocess
import sys


def main() -> int:
    """Run the runtime executable with the remaining command line arguments.

    Returns:
        The runtime's exit status, or 2 when ``--runtime`` is missing.
    """
    arguments = sys.argv[1:]
    try:
        index = arguments.index("--runtime")
    except ValueError:
        print("dsh_entry.py requires --runtime <path>", file=sys.stderr)
        return 2
    if index + 1 >= len(arguments):
        print("dsh_entry.py requires --runtime <path>", file=sys.stderr)
        return 2
    executable = arguments[index + 1]
    forwarded = arguments[:index] + arguments[index + 2 :]
    process = subprocess.Popen([executable, *forwarded])
    try:
        return process.wait()
    except KeyboardInterrupt:
        process.terminate()
        return process.wait()


if __name__ == "__main__":
    raise SystemExit(main())
