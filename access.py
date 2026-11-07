"""Gate the Windows desktop tools behind AstrBot's full file-access mode.

Desktop automation reaches everything the AstrBot process can reach, so it is
only safe in conversations that already grant unrestricted local access. The
gate has two independent layers:

* schema layer: ``on_llm_request`` removes ``winmcp_*`` from ``req.func_tool``
  for non-FULL conversations, so the model never sees the tools;
* execution layer: every retained tool re-checks the mode at call time. This
  covers tools captured before a mode switch, subagent/handoff tool sets that
  bypass the request hook, and any future injection path.

A core build without ``astrbot.core.tools.fs_access`` predates the mode
feature; there is nothing to gate on, so the plugin keeps working unchanged.

Author: elecvoid243 (2026-11-08)
"""

from __future__ import annotations

from typing import Any

try:
    from astrbot.core.tools import fs_access
except ImportError:  # pragma: no cover - AstrBot without file access modes
    fs_access = None

FULL_ACCESS = "full"


def config_of(owner: Any, umo: str) -> Any:
    """Read one conversation's effective config through any context owner.

    Args:
        owner: Object exposing ``get_config`` (a Star or AstrBot context).
        umo: Unified message origin of the conversation.

    Returns:
        The config mapping, or None when the owner or lookup is unavailable.
    """
    get_config = getattr(owner, "get_config", None)
    if not callable(get_config):
        return None
    try:
        return get_config(umo=umo)
    except Exception:
        return None


async def effective_mode(umo: str, config: Any = None) -> str:
    """Resolve the effective file-access mode of one conversation.

    Mirrors ``fs_access.get_mode`` outside a tool-call context: an explicit
    per-conversation override wins, otherwise the configured default applies.
    The persisted override is hydrated first so a restart does not silently
    degrade to the config default.

    Args:
        umo: Unified message origin of the conversation.
        config: That conversation's config mapping, when readable.

    Returns:
        ``"full"``, ``"workspace"`` or ``"readonly"``; ``"full"`` when the
        core has no file-access mode at all.
    """
    if fs_access is None:
        return FULL_ACCESS
    try:
        await fs_access.load_mode_for_umo(umo)
    except Exception:
        # Hydration is best effort: the in-process override and the configured
        # default still apply, exactly like the synchronous core tool paths.
        pass
    default = fs_access.FileAccessMode.FULL
    try:
        if callable(getattr(config, "get", None)):
            default = fs_access.resolve_default(config)
    except Exception:
        pass
    mode = fs_access.get_mode_for_umo(umo, default=default)
    return str(getattr(mode, "value", mode))
