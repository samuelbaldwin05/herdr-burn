"""Read/write the herdr sidebar row layouts that render our badges.

herdr has TWO sidebar lists with separate row templates, fed by two separate
metadata surfaces (see docs/herdr.md):

* **Agent rows** under ``[ui.sidebar.agents.rows_by_agent]`` render one entry per
  agent pane. Built-ins: ``state_icon, state_text, workspace, tab, pane, agent,
  terminal_title, terminal_title_stripped``. Custom *pane* tokens appear as
  ``$name``; we report ``$burn``.
* **Space rows** under ``[ui.sidebar.spaces]`` render one entry per workspace.
  Built-ins: ``state_icon, state_text, workspace, branch, git_status``. Custom
  *workspace* tokens appear as ``$name``; we report ``$burn_total``.

Pushing a token displays nothing on its own: the matching row template has to
reference it, and ``herdr config check`` will NOT warn you when it doesn't. That
silent failure is the reason this module exists rather than a README paragraph
telling people to hand-edit TOML.

herdr's config has nested tables and arrays-of-arrays that our flat config parser
can't handle, so we read with ``tomllib`` when available and write by targeted,
backed-up text edits of just the line we own. Every write is validated with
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
    return _replace_key_line(
        text,
        SECTION,
        AGENT,
        claude_line,
        "# herdr-burn: which components show in the Claude sidebar entry.",
    )


def _replace_key_line(
    text: str, header: str, key: str, line: str, comment: str
) -> str:
    """Set ``key = ...`` inside ``header`` to ``line``, creating either if missing.

    A targeted text edit rather than a parse/re-emit: herdr's config has nested
    tables, inline styles, and the user's own comments, and round-tripping it
    through a writer would lose all of that. We only ever touch the one line we
    own.
    """
    lines = text.splitlines()
    hdr_idx = None
    for i, ln in enumerate(lines):
        if ln.strip() == header:
            hdr_idx = i
            break

    if hdr_idx is None:
        block = [""] if lines and lines[-1].strip() else []
        block += [comment, header, line]
        return "\n".join(lines + block) + "\n"

    # Search within the section (until the next table header) for the key.
    end = len(lines)
    for j in range(hdr_idx + 1, len(lines)):
        if lines[j].lstrip().startswith("["):
            end = j
            break
    for j in range(hdr_idx + 1, end):
        stripped = lines[j].lstrip()
        if stripped.startswith(key) and "=" in stripped:
            if stripped.split("=", 1)[0].strip() == key:
                lines[j] = line
                return "\n".join(lines) + "\n"
    lines.insert(hdr_idx + 1, line)
    return "\n".join(lines) + "\n"


# --- space rows: the workspace-total badge ----------------------------------

SPACES_SECTION = "[ui.sidebar.spaces]"
SPACES_KEY = "rows"
BURN_TOTAL = "$burn_total"

# herdr's own default space rows. Used as the base when the user has never
# customized the section, so enabling our badge doesn't silently drop branch and
# git status off their workspace list.
DEFAULT_SPACE_ROWS: List[List[str]] = [
    ["state_icon", "workspace"],
    ["branch", "git_status"],
]


def compose_space_rows(rows: List[List[str]], enabled: bool) -> List[List[str]]:
    """Add or remove ``$burn_total`` in ``rows`` (pure).

    The badge gets its own trailing row: space rows are narrow and the total can
    be wide (``!! $9.81 (4)``), so sharing a line with ``branch`` truncates.
    Empty rows are dropped so removing the badge doesn't leave a blank line.
    """
    stripped = [[c for c in row if c != BURN_TOTAL] for row in rows]
    out = [row for row in stripped if row]
    if enabled:
        out.append([BURN_TOTAL])
    return out


def serialize_space_rows(rows: List[List[str]]) -> str:
    """Render space rows as a TOML ``rows = [[...]]`` line (pure)."""
    inner = ", ".join(
        "[" + ", ".join('"{}"'.format(c) for c in row) + "]" for row in rows
    )
    return "{} = [{}]".format(SPACES_KEY, inner)


def read_space_rows(path: Optional[str] = None) -> List[List[str]]:
    """Current space rows, falling back to herdr's defaults when unset."""
    if path is None:
        path = herdr_config_path()
    if tomllib is None:
        return [list(r) for r in DEFAULT_SPACE_ROWS]
    try:
        with open(path, "rb") as fh:
            data = tomllib.load(fh)
    except (OSError, ValueError):
        return [list(r) for r in DEFAULT_SPACE_ROWS]
    try:
        rows = data["ui"]["sidebar"]["spaces"][SPACES_KEY]
    except (KeyError, TypeError):
        return [list(r) for r in DEFAULT_SPACE_ROWS]
    if isinstance(rows, list):
        return [list(r) for r in rows if isinstance(r, list)]
    return [list(r) for r in DEFAULT_SPACE_ROWS]


def space_burn_enabled(path: Optional[str] = None) -> bool:
    """True when a space row already references ``$burn_total``."""
    return any(BURN_TOTAL in row for row in read_space_rows(path))


def write_space_burn(enabled: bool, path: Optional[str] = None) -> str:
    """Add/remove the ``$burn_total`` space row. Returns the backup path."""
    if path is None:
        path = herdr_config_path()
    line = serialize_space_rows(compose_space_rows(read_space_rows(path), enabled))

    try:
        with open(path, "r", encoding="utf-8") as fh:
            text = fh.read()
    except FileNotFoundError:
        text = ""

    backup = ""
    if text:
        backup = "{}.bak.{}".format(path, time.strftime("%Y%m%d-%H%M%S"))
        shutil.copy2(path, backup)

    new_text = _replace_key_line(
        text,
        SPACES_SECTION,
        SPACES_KEY,
        line,
        "# herdr-burn: workspace-total badge on the workspace list.",
    )
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(new_text)
    os.replace(tmp, path)
    return backup


def apply_space_burn(enabled: bool) -> str:
    """Write the space rows, validate with herdr, reload, roll back if rejected."""
    import herdr  # local import: herdr_config stays importable without herdr

    backup = write_space_burn(enabled)
    check = herdr.config_check()
    if check is None:
        return "wrote space rows (herdr CLI not found - reload herdr manually)"
    if "ok" in check.lower() and "error" not in check.lower():
        if herdr.reload_config():
            return "wrote space rows and reloaded herdr"
        return "wrote space rows (config valid; reload failed - applies next launch)"
    if backup and os.path.isfile(backup):
        shutil.copy2(backup, herdr_config_path())
        return "herdr REJECTED the config; rolled back to {}\n{}".format(backup, check)
    return "herdr rejected the config and no backup existed:\n{}".format(check)
