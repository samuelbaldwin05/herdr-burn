"""One-command setup / teardown / doctor for herdr-burn.

This is the install experience: `herdr-burn setup` does everything herdr-ctx
leaves to the user — it wires the statusLine reporter AND programmatically adds
the ``$burn`` sidebar row to herdr's config (validated + reloaded), so there is
no manual TOML editing. `teardown` reverses both. `doctor` diagnoses a broken
install.

Each entry point performs I/O and prints progress, returning an exit code (0 =
success / healthy). File edits are backed up and reversible; herdr CLI calls are
best-effort and degrade cleanly when herdr isn't reachable (or when
``HERDR_BURN_DISABLE_CLI`` is set for tests).
"""
from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config  # noqa: E402
import herdr  # noqa: E402
import herdr_config as hc  # noqa: E402
import install_statusline as inst  # noqa: E402

BURN = "$burn"


def _claude_dir() -> str:
    return os.path.join(os.path.expanduser("~"), ".claude")


def _apply_sidebar(enabled) -> str:
    """Write the sidebar rows, validate, and reload. Returns a status line."""
    return "sidebar: " + hc.apply_and_reload(enabled)


def setup() -> int:
    print("herdr-burn setup")
    print("")

    # 1. Preflight.
    print("Preflight:")
    print("  python:    {}".format(sys.executable or "python"))
    hb = herdr.bin_path()
    print("  herdr CLI: {}".format(hb or "not found (badge push + reload will be skipped)"))
    if os.path.isdir(_claude_dir()):
        print("  ~/.claude: ok")
    else:
        print("  ~/.claude: MISSING — is Claude Code installed? Aborting.")
        return 1
    print("")

    # 2. statusLine reporter (prints its own result; idempotent + backed up).
    print("Reporter:")
    inst.install()
    print("")

    # 3. Sidebar rows (this is what herdr-ctx makes you do by hand). Two lists,
    #    two metadata surfaces: $burn on the agent rows, $burn_total on the
    #    space rows. See docs/herdr.md.
    print("Sidebar:")
    enabled = hc.read_enabled()
    if BURN not in enabled:
        enabled.append(BURN)
    print("  " + _apply_sidebar(enabled))
    print("  workspace total: " + hc.apply_space_burn(True))
    print("")

    print("Done. Open a NEW Claude pane for the badge to appear")
    print("(Claude reads its statusLine setting at session start).")
    print("Tune what shows with:  herdr-burn --settings")
    return 0


def teardown() -> int:
    print("herdr-burn teardown")
    print("")

    print("Reporter:")
    inst.uninstall()
    print("")

    print("Sidebar:")
    enabled = hc.read_enabled()
    if BURN in enabled:
        enabled.remove(BURN)
        print("  " + _apply_sidebar(enabled))
    else:
        print("  $burn not present; nothing to remove")
    if hc.space_burn_enabled():
        print("  workspace total: " + hc.apply_space_burn(False))
    else:
        print("  $burn_total not present; nothing to remove")
    print("")

    # Clear any token still sitting on the workspace, else the last total lingers
    # in herdr's state until the server restarts.
    wid = herdr.workspace_id()
    if wid:
        herdr.clear_workspace_metadata(wid, "burn_total")

    print("Done. herdr-burn is uninstalled. Your settings.json backup(s) remain in ~/.claude.")
    return 0


def _check(label: str, ok: bool, detail: str = "") -> bool:
    mark = "OK  " if ok else "FAIL"
    line = "  [{}] {}".format(mark, label)
    if detail:
        line += " - {}".format(detail)
    print(line)
    return ok


def _warn(label: str, ok: bool, detail: str = "") -> None:
    mark = "OK  " if ok else "WARN"
    line = "  [{}] {}".format(mark, label)
    if detail:
        line += " - {}".format(detail)
    print(line)


def doctor() -> int:
    print("herdr-burn doctor")
    print("")
    fails = 0

    # Critical: Claude present + reporter installed.
    if not _check("Claude Code (~/.claude)", os.path.isdir(_claude_dir())):
        fails += 1

    settings = {}
    settings_path = inst.claude_settings_path()
    try:
        import json

        with open(settings_path, encoding="utf-8") as fh:
            settings = json.load(fh)
    except (OSError, ValueError):
        settings = {}
    installed = isinstance(settings.get(inst.MARKER), dict)
    if not _check("reporter installed in settings.json", installed,
                  "run: herdr-burn setup" if not installed else ""):
        fails += 1
    if installed:
        cmd = (settings.get("statusLine") or {}).get("command", "")
        _warn("statusLine points at report.py", "report.py" in cmd, cmd or "(empty)")

    # Critical: sidebar references $burn, else the badge never renders.
    enabled = hc.read_enabled()
    if not _check("$burn in herdr sidebar agent rows", BURN in enabled,
                  hc.herdr_config_path()):
        fails += 1

    # Warnings: environment things that don't fail the install outright.
    space_on = hc.space_burn_enabled()
    _warn("$burn_total in herdr space rows", space_on,
          "" if space_on else "workspace total won't render; run: herdr-burn setup")
    _warn("herdr CLI reachable", herdr.bin_path() is not None,
          herdr.bin_path() or "not on PATH / HERDR_BIN_PATH unset")
    pid = herdr.pane_id()
    _warn("running inside a herdr pane", pid is not None, pid or "HERDR_PANE_ID unset")
    wid = herdr.workspace_id()
    _warn("workspace id visible", wid is not None,
          wid or "HERDR_WORKSPACE_ID unset (no workspace total)")

    cfg_path = config.config_path()
    _warn("config file", os.path.isfile(cfg_path), cfg_path)

    # Nice-to-have: are the badges live right now?
    if pid and herdr.bin_path():
        tokens = herdr.pane_tokens(pid)
        if isinstance(tokens, dict) and tokens.get("burn"):
            _warn("live badge on this pane", True, tokens["burn"])
        else:
            _warn("live badge on this pane", False, "none yet (send a message in a new pane)")
    if wid and herdr.bin_path():
        wtokens = herdr.workspace_tokens(wid)
        if isinstance(wtokens, dict) and wtokens.get("burn_total"):
            _warn("live workspace total", True, wtokens["burn_total"])
        else:
            _warn("live workspace total", False, "none yet (send a message in a herdr pane)")

    print("")
    if fails:
        print("{} critical issue(s). See FAIL lines above.".format(fails))
        return 1
    print("Healthy.")
    return 0
