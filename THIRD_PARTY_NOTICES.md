# Third-party components

The offline archive includes CPython 3.14.0 from python.org, Windows-MCP 0.8.8
from PyPI, and its resolved Python dependencies. These are separate works with
their own licenses. The plugin does not relicense them under its own MIT license.

- Windows-MCP: https://github.com/CursorTouch/Windows-MCP (MIT, copyright 2025 JEOMON GEORGE).
- CPython: https://www.python.org/ (PSF license; see runtime/python/LICENSE.txt).
- Python dependency licenses and metadata are retained in each distribution's
  runtime/python/Lib/site-packages/*.dist-info directory and accompanying files.
- Exact dependency versions and wheel SHA-256 hashes are recorded in
  runtime/requirements.lock and runtime/manifest.json.
- Source distributions for Levenshtein, python-Levenshtein, and fuzzywuzzy
  accompany the offline package in runtime/third_party_sources. Their GPL
  license files remain in the installed distributions and the source archives.
- The source plugin retains the locally built Pyperclip wheel in scripts/wheels
  to reproduce the artifact checksum when upstream only distributes an sdist.

Windows-MCP provides the desktop tools. This plugin independently implements
AstrBot lifecycle management, access checks, and offline packaging.

The offline archive also includes the DeepSeek Harness CUA runtime:

- DeepSeek Harness (`deepseek-harness-runtime-bin` 0.3.0rc2 and the
  `@deepseek-ai/dsh-cua-windows` 0.3.0-rc.2 native helper):
  https://github.com/deepseek-ai/deepseek-harness (MIT).
- Its license and third-party notices are retained in `runtime/dsh/licenses/`.
- Exact versions and SHA-256 hashes are recorded in `runtime/manifest.json`.
