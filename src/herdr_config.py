"""Read/write the herdr sidebar agent-row layout for the Claude agent.

herdr renders each agent's sidebar entry from row templates under
``[ui.sidebar.agents.rows_by_agent]`` in the user's ``config.toml``. Each row is
a list of component ids; built-ins are ``state_icon, state_text, workspace, tab,
pane, agent, terminal_title, terminal_title_stripped`` and any custom
metadata token appears as ``$name`` (herdr-burn reports ``$burn``).

This module lets the settings UI toggle which components appear. herdr's config
has nested tables and arrays-of-arrays that our flat config parser can't handle,
so we read with ``tomllib`` when available and write by a targeted, backed-up
text edit of just the ``claude = [...]`` line. Every write is validated with
``herdr config check`` by the caller and can be rolled back from the backup.
"""
from __future__ import annotations

import os
import shutil
import time
from typing import Dict, List, Optional

try:  # Python 3.11+
    import tomllib  # type: ignore
except Exception:  # pragma: no cover
    tomllib = None

AGENT = "claude"
SECTION = "[ui.sidebar.agents.rows_by_agent]"

# Components the user can toggle, in display order, with friendly labels.
COMPONENTS: List[tuple] = [
    ("state_icon", "Status icon"),
    ("workspace", "Workspace name"),
    ("tab", "Tab name"),
    ("pane", "Pane id"),
    ("agent", "Agent name (e.g. 'claude')"),
    ("terminal_title_stripped", "Task description"),
    ("$burn", "herdr-burn cost badge"),
]
COMPONENT_IDS = [c[0] for c in COMPONENTS]

# Composition template: each inner list is one sidebar row; enabled components
# keep their slot, empty rows are dropped. This mirrors herdr's own default and
# keeps the "chips" together on the first line.
ROW_GROUPS: List[List[str]] = [
    ["state_icon", "workspace", "tab", "pane"],
    ["agent"],
    ["terminal_title_stripped"],
    ["$burn"],
]

DEFAULT_ENABLED = ["state_icon", "workspace", "tab", "terminal_title_stripped", "$burn"]


def herdr_config_path() -> str:
    appdata = os.environ.get("APPDATA") or os.path.join(
        os.path.expanduser("~"), "AppData", "Roaming"
    )
    return os.path.join(appdata, "herdr", "config.toml")


def compose_rows(enabled: List[str]) -> List[List[str]]:
    """Build herdr row templates from the set of enabled component ids (pure)."""
    enabled_set = set(enabled)
    rows = []
    for group in ROW_GROUPS:
        row = [c for c in group if c in enabled_set]
        if row:
            rows.append(row)
    return rows


def serialize_rows(rows: List[List[str]]) -> str:
    """Render rows as a TOML inline array-of-arrays value (pure)."""
    inner = ", ".join(
        "[" + ", ".join('"{}"'.format(c) for c in row) + "]" for row in rows
    )
    return "{} = [{}]".format(AGENT, inner)


def read_enabled(path: Optional[str] = None) -> List[str]:
    """Return the currently enabled components (flattened from the config).

    Falls back to ``DEFAULT_ENABLED`` when the file/section is absent or cannot
    be parsed. Order follows ``COMPONENT_IDS``.
    """
    if path is None:
        path = herdr_config_path()
    rows = _read_claude_rows(path)
    if rows is None:
        return list(DEFAULT_ENABLED)
    flat = {c for row in rows for c in row}
    return [c for c in COMPONENT_IDS if c in flat]


def _read_claude_rows(path: str) -> Optional[List[List[str]]]:
    if tomllib is None:
        return None
    try:
        with open(path, "rb") as fh:
            data = tomllib.load(fh)
    except (OSError, ValueError):
        return None
    try:
        rows = data["ui"]["sidebar"]["agents"]["rows_by_agent"][AGENT]
    except (KeyError, TypeError):
        return None
    if isinstance(rows, list):
        return [list(r) for r in rows if isinstance(r, list)]
    return None


def write_enabled(enabled: List[str], path: Optional[str] = None) -> str:
    """Persist the enabled components into the herdr config. Returns backup path.

    Backs up the file, then replaces (or inserts) the ``claude = [...]`` line
    under ``[ui.sidebar.agents.rows_by_agent]`` without disturbing the rest of
    the config. Creates the section if missing.
    """
    if path is None:
        path = herdr_config_path()
    line = serialize_rows(compose_rows(enabled))

    try:
        with open(path, "r", encoding="utf-8") as fh:
            text = fh.read()
    except FileNotFoundError:
        text = ""

    backup = ""
    if text:
        backup = "{}.bak.{}".format(path, time.strftime("%Y%m%d-%H%M%S"))
        shutil.copy2(path, backup)

    new_text = _replace_claude_line(text, line)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(new_text)
    os.replace(tmp, path)
    return backup


def apply_and_reload(enabled: List[str]) -> str:
    """Write the sidebar rows, validate with herdr, reload, roll back if rejected.

    Returns a human-readable status line. Shared by the settings TUI, the
    `setup`/`teardown` commands, and the one-shot `sidebar` CLI command so the
    write+validate+reload behavior lives in exactly one place.
    """
    import herdr  # local import: herdr_config stays importable without herdr

    backup = write_enabled(enabled)
    check = herdr.config_check()
    if check is None:
        return "wrote sidebar rows (herdr CLI not found - reload herdr manually)"
    if "ok" in check.lower() and "error" not in check.lower():
        if herdr.reload_config():
            return "wrote sidebar rows and reloaded herdr"
        return "wrote sidebar rows (config valid; reload failed - applies next launch)"
    if backup and os.path.isfile(backup):
        shutil.copy2(backup, herdr_config_path())
        return "herdr REJECTED the config; rolled back to {}\n{}".format(backup, check)
    return "herdr rejected the config and no backup existed:\n{}".format(check)


def _replace_claude_line(text: str, claude_line: str) -> str:
    """Return ``text`` with the section's ``claude = ...`` line set to ``claude_line``."""
    lines = text.splitlines()
    header = "[ui.sidebar.agents.rows_by_agent]"
    hdr_idx = None
    for i, ln in enumerate(lines):
        if ln.strip() == header:
            hdr_idx = i
            break

    if hdr_idx is None:
        block = [""] if lines and lines[-1].strip() else []
        block += [
            "# herdr-burn: which components show in the Claude sidebar entry.",
            header,
            claude_line,
        ]
        return "\n".join(lines + block) + "\n"

    # Search within the section (until the next table header) for a claude line.
    end = len(lines)
    for j in range(hdr_idx + 1, len(lines)):
        if lines[j].lstrip().startswith("["):
            end = j
            break
    for j in range(hdr_idx + 1, end):
        stripped = lines[j].lstrip()
        if stripped.startswith(AGENT) and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key == AGENT:
                lines[j] = claude_line
                return "\n".join(lines) + "\n"
    lines.insert(hdr_idx + 1, claude_line)
    return "\n".join(lines) + "\n"
