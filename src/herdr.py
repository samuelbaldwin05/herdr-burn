"""Best-effort wrapper around the herdr CLI.

The entire herdr CLI is the plugin API; we always call it via ``$HERDR_BIN_PATH``
(never a hardcoded ``herdr``) so it stays portable across the Unix-socket and
Windows-named-pipe transports. Every call here is BEST EFFORT: if herdr is not on
the environment (e.g. Claude Code running outside a herdr pane), or a subcommand
is unavailable, the function returns a falsy value instead of raising. A status
line reporter must never crash Claude Code, so callers rely on that contract.

herdr exposes TWO display-only metadata surfaces, and they feed two different
sidebar lists (see docs/herdr.md):

    herdr pane      report-metadata <PANE_ID>      --source <ID> --token N=V
    herdr workspace report-metadata <WORKSPACE_ID> --source <ID> --token N=V

Pane tokens render in the agent rows (``[ui.sidebar.agents]``); workspace tokens
render in the space rows (``[ui.sidebar.spaces]``). We push ``burn`` to the pane
and ``burn_total`` to the workspace. Pushing alone displays nothing: a row
template must reference the token as ``$name``.

Verified against herdr 0.8.0-preview.2026-08-04.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from typing import List, Optional


def bin_path() -> Optional[str]:
    """Path to the herdr CLI.

    Prefer ``$HERDR_BIN_PATH`` (injected for herdr-spawned subprocesses). When
    that is absent -- e.g. this runs as Claude Code's statusLine hook, which does
    not inherit it -- fall back to ``herdr`` on ``PATH``. Tests set
    ``HERDR_BURN_DISABLE_CLI`` to force this to None and stay hermetic.
    """
    if os.environ.get("HERDR_BURN_DISABLE_CLI"):
        return None
    return os.environ.get("HERDR_BIN_PATH") or shutil.which("herdr")


def pane_id() -> Optional[str]:
    """The current pane's id, present when we run inside a herdr pane subtree."""
    return os.environ.get("HERDR_PANE_ID")


def workspace_id() -> Optional[str]:
    """The current workspace's id (e.g. ``w1``).

    Injected into every herdr-managed pane alongside ``HERDR_PANE_ID``, so the
    statusLine reporter sees it for free. Note this is NOT one of the
    ``HERDR_PLUGIN_*`` variables, which only plugin-spawned processes get.
    """
    return os.environ.get("HERDR_WORKSPACE_ID")


def _run(args: List[str], timeout: float = 5.0) -> Optional[subprocess.CompletedProcess]:
    b = bin_path()
    if not b:
        return None
    try:
        return subprocess.run(
            [b] + args,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            timeout=timeout,
            check=False,
        )
    except Exception:
        return None


def _metadata(
    scope: str, target: str, name: str, value: Optional[str], source: str
) -> bool:
    """Push or clear one metadata token on a pane or workspace. True on clean exit.

    ``scope`` is ``pane`` or ``workspace``; both take the id as a leading
    positional (NOT a flag) and require ``--source``. ``value=None`` clears.
    """
    args = [scope, "report-metadata", target, "--source", source]
    if value is None:
        args += ["--clear-token", name]
    else:
        args += ["--token", "{}={}".format(name, value)]
    proc = _run(args)
    return bool(proc and proc.returncode == 0)


def report_metadata(pane_id: str, name: str, value: str, source: str = "burn") -> bool:
    """Push a display-only metadata token onto ``pane_id``.

    Renders only where an agent row template references ``$<name>``.
    """
    return _metadata("pane", pane_id, name, value, source)


def clear_metadata(pane_id: str, name: str, source: str = "burn") -> bool:
    """Remove a previously reported token from ``pane_id``."""
    return _metadata("pane", pane_id, name, None, source)


def report_workspace_metadata(
    workspace_id: str, name: str, value: str, source: str = "burn"
) -> bool:
    """Push a display-only metadata token onto ``workspace_id``.

    Renders only where a SPACE row template (``[ui.sidebar.spaces]``) references
    ``$<name>``. This is the workspace-total badge, the one thing no
    single-session tool can show.
    """
    return _metadata("workspace", workspace_id, name, value, source)


def clear_workspace_metadata(
    workspace_id: str, name: str, source: str = "burn"
) -> bool:
    """Remove a previously reported token from ``workspace_id``."""
    return _metadata("workspace", workspace_id, name, None, source)


def notify(message: str, level: str = "warn") -> bool:
    """No-op: herdr 0.8.0-preview exposes no CLI to POST a notification.

    ``herdr notification`` only has ``show``. Threshold crossings are surfaced
    through the badge marker (``!``/``!!``) instead. Kept as a stub so callers
    need not special-case it and a future herdr can wire it up here.
    """
    return False


def reload_config() -> bool:
    """Ask the running herdr server to reload config.toml. True on clean exit."""
    proc = _run(["server", "reload-config"])
    return bool(proc and proc.returncode == 0)


def config_check() -> Optional[str]:
    """Return herdr's config validation output, or None if the CLI is absent."""
    proc = _run(["config", "check"])
    if not proc:
        return None
    return (proc.stdout or b"").decode("utf-8", "replace").strip()


def pane_tokens(pane_id: str) -> Optional[dict]:
    """Return the display-only metadata tokens currently on ``pane_id``, or None.

    Best effort; used by ``doctor`` to show whether a badge is live on the pane.
    """
    proc = _run(["pane", "get", pane_id])
    if not proc or proc.returncode != 0 or not proc.stdout:
        return None
    try:
        data = json.loads(proc.stdout.decode("utf-8", "replace"))
    except Exception:
        return None
    pane = data.get("result", {}).get("pane", {}) if isinstance(data, dict) else {}
    tokens = pane.get("tokens")
    return tokens if isinstance(tokens, dict) else None


def workspace_tokens(workspace_id: str) -> Optional[dict]:
    """The metadata tokens currently on ``workspace_id``, or None. Best effort."""
    proc = _run(["workspace", "get", workspace_id])
    if not proc or proc.returncode != 0 or not proc.stdout:
        return None
    try:
        data = json.loads(proc.stdout.decode("utf-8", "replace"))
    except Exception:
        return None
    ws = data.get("result", {}).get("workspace", {}) if isinstance(data, dict) else {}
    tokens = ws.get("tokens")
    return tokens if isinstance(tokens, dict) else None


def list_panes() -> Optional[list]:
    """Return a list of pane dicts if herdr can enumerate them, else None.

    ``herdr pane list`` exists and already returns JSON by default; the
    ``--json`` flag itself is unverified, hence the tolerant parsing of both a
    bare array and a ``{"panes": [...]}`` envelope. Nothing depends on this: the
    overlay reads the per-pane state files instead.
    """
    proc = _run(["pane", "list", "--json"])
    if not proc or proc.returncode != 0 or not proc.stdout:
        return None
    try:
        data = json.loads(proc.stdout.decode("utf-8", "replace"))
    except Exception:
        return None
    if isinstance(data, dict):
        data = data.get("panes", [])
    return data if isinstance(data, list) else None
