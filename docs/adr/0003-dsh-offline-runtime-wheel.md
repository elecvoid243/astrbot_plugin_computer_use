# DSH 离线运行时用 runtime wheel 加外置 helper

离线包的 DSH 运行时使用 PyPI 的 `deepseek-harness-runtime-bin==0.3.0rc2` win_amd64 单 exe（免 Node），另带 `@deepseek-ai/dsh-cua-windows@0.3.0-rc.2` 的 native helper，通过 `--patch` 设置 `helperPath`。该 exe 的虚拟文件系统找不到内置 helper，且它的 Windows 文件沙箱在 SEA 下因缺 `koffi.node` 而失败，所以必须设置 `DSH_PERMISSION_MODE=danger-full-access`。

## Consequences

- 这是体积最小的离线方案（约 160 MB）；代价是 DSH 的文件沙箱不生效，信任边界与插件里可执行 PowerShell 的 Windows-MCP 相同，由管理员 + full-access 门禁承担。
- 比 DSH Desktop 的 0.3.0-rc.4 旧一个 rc；匹配 rc4 要用 npm 0.3.0-rc.4 + Node 24.22.3（约 750 MB）或 DSH Desktop（1.1 GB），不采用。
