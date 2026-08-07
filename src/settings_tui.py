"""Settings page for herdr-burn.

Launched by ``herdr-burn --settings`` (see cli.py). herdr v1 has no native
settings GUI, so this is a plugin-owned terminal UI. It has two sections:

  1. Badge contents  -> herdr-burn's own config.toml (what the $burn badge shows).
  2. Sidebar layout  -> the herdr config.toml agent-row template (which components
     appear in the Claude sidebar entry: status icon, agent name, task
     description, the $burn badge, ...). Saving here validates with
     ``herdr config check`` and reloads the running server.

No curses -- a numbered prompt loop, portable across the terminals herdr hosts.
Run in a normal terminal (herdr panes may auto-launch an agent). ``--show`` dumps
the current herdr-burn config non-interactively.
"""
from __future__ import annotations

import os
import sys
from typing import Any, Dict, List, Tuple

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config  # noqa: E402
import herdr  # noqa: E402
import herdr_config  # noqa: E402

# Badge-content fields, in order: (key, label, help/allowed values).
FIELDS: List[Tuple[str, str, str]] = [
    ("mode", "Cost mode preset", "api | quota | auto (sets the toggles below)"),
    ("default_mode", "auto fallback mode", "api | quota"),
    ("show_dollars", "Show dollar amount", "true | false"),
    ("show_tokens", "Show token amount", "true | false"),
    ("show_context_pct", "Show context %", "true | false (of model context window)"),
    ("show_plan_pct", "Show plan limit %", "true | false (of your session limit)"),
    ("show_markers", "Show !/!! markers", "true | false"),
    ("pane_ceiling_usd", "Per-pane $ ceiling", "float USD (drives warn/crit on $)"),
    ("warn_ratio", "Warn at ratio", "0.0-1.0 of a ceiling/limit"),
    ("crit_ratio", "Crit at ratio", "0.0-2.0 of a ceiling/limit"),
    ("plan_limit_tokens", "Plan limit budget", "int tokens; 0 = unknown"),
    ("plan_limit_window_hours", "Plan limit window", "hours (24 = daily, 168 = weekly)"),
    ("cache_write_flag_ratio", "Flag cache-write over", "0.0-1.0 share of spend"),
    ("pricing_table", "Custom rates.json", "path; empty = bundled"),
    ("stale_after_ms", "Overlay stale after (ms)", "int milliseconds"),
]


def _validate(key: str, value: str) -> Tuple[bool, Any, str]:
    """Return (ok, coerced_value, error_message)."""
    value = value.strip()
    if key == "mode":
        if value not in config.VALID_MODES:
            return False, None, "mode must be one of {}".format(config.VALID_MODES)
        return True, value, ""
    if key == "default_mode":
        if value not in ("api", "quota"):
            return False, None, "default_mode must be api or quota"
        return True, value, ""
    if key in config.BOOL_KEYS:
        return True, value.lower() in ("1", "true", "yes", "on"), ""
    if key == "pricing_table":
        if value and not os.path.isfile(os.path.expanduser(value)):
            return False, None, "no such file: {}".format(value)
        return True, value, ""
    typ = config._TYPES.get(key, str)
    try:
        coerced = typ(value)
    except ValueError:
        return False, None, "expected {}".format(typ.__name__)
    if key.endswith("_ratio") and coerced < 0:
        return False, None, "must be >= 0"
    return True, coerced, ""


# --- non-interactive dump ----------------------------------------------------

def show(cfg: Dict[str, Any]) -> None:
    for key, _label, _hint in FIELDS:
        print("{:<26} = {}".format(key, cfg.get(key, config.DEFAULTS[key])))


# --- top-level menu ----------------------------------------------------------

def _menu_text() -> str:
    return (
        "\n  herdr-burn settings\n\n"
        "   1. Badge contents   (what the $burn badge shows)\n"
        "   2. Sidebar layout   (which components show in the Claude sidebar row)\n\n"
        "   Enter a number, or esc / q to exit.\n"
    )


def _read_choice(prompt: str = "> ") -> str:
    """Read a menu choice; map the Esc key (Esc-then-Enter) to 'esc'."""
    choice = input(prompt).strip().lower()
    if choice.startswith("\x1b"):  # Esc keypress arrives as the escape char
        return "esc"
    return choice


def main_menu() -> int:
    while True:
        print(_menu_text())
        try:
            choice = _read_choice()
        except EOFError:
            return 0
        if choice in ("q", "quit", "esc"):
            return 0
        if choice == "1":
            if badge_editor() == "quit":
                return 0
        elif choice == "2":
            if sidebar_editor() == "quit":
                return 0
        else:
            print("Unrecognized input.")


# --- section 1: badge contents ----------------------------------------------

def _render_badge(cfg: Dict[str, Any]) -> str:
    lines = ["", "  Badge contents  ({})".format(config.config_path()), ""]
    for i, (key, label, hint) in enumerate(FIELDS, start=1):
        val = cfg.get(key, config.DEFAULTS[key])
        shown = '""' if val == "" else val
        lines.append("  {:>2}. {:<26} {}".format(i, label, shown))
        lines.append("      {:<26} ({})".format("", hint))
    lines.append("")
    lines.append("  Number to edit, s to save, b to go back, esc / q to exit.")
    lines.append("")
    return "\n".join(lines)


def badge_editor() -> str:
    cfg = config.load_config()
    dirty = False
    while True:
        print(_render_badge(cfg))
        try:
            choice = _read_choice()
        except EOFError:
            return "quit"
        if choice in ("b", "back"):
            if dirty:
                print("Discarded unsaved changes.")
            return "back"
        if choice in ("q", "quit", "esc"):
            if dirty:
                print("Discarded unsaved changes.")
            return "quit"
        if choice in ("s", "save"):
            config.save_config(cfg)
            print("Saved to {} (takes effect on the next message).".format(config.config_path()))
            dirty = False
            continue
        if not choice.isdigit() or not (1 <= int(choice) <= len(FIELDS)):
            print("Unrecognized input.")
            continue
        key, label, hint = FIELDS[int(choice) - 1]
        current = cfg.get(key, config.DEFAULTS[key])
        try:
            raw = input("{} [{}] ({}): ".format(label, current, hint))
        except EOFError:
            return "back"
        if raw.strip() == "":
            continue
        ok, coerced, err = _validate(key, raw)
        if not ok:
            print("  ! {}".format(err))
            continue
        cfg[key] = coerced
        if key == "mode":
            config.apply_mode_preset(cfg)
            print("  (applied {} preset to the show_* toggles)".format(coerced))
        dirty = True


# --- section 2: herdr sidebar layout ----------------------------------------

def _render_sidebar(enabled: List[str]) -> str:
    lines = ["", "  Sidebar layout  ({})".format(herdr_config.herdr_config_path()), ""]
    for i, (cid, label) in enumerate(herdr_config.COMPONENTS, start=1):
        mark = "[x]" if cid in enabled else "[ ]"
        lines.append("  {:>2}. {} {:<28} ({})".format(i, mark, label, cid))
    lines.append("")
    preview = herdr_config.compose_rows(enabled)
    lines.append("  Preview rows: {}".format(preview or "(empty)"))
    lines.append("")
    lines.append("  Number to toggle, s to save + reload herdr, b to go back, esc / q to exit.")
    lines.append("")
    return "\n".join(lines)


def sidebar_editor() -> str:
    enabled = herdr_config.read_enabled()
    ids = herdr_config.COMPONENT_IDS
    dirty = False
    while True:
        print(_render_sidebar(enabled))
        try:
            choice = _read_choice()
        except EOFError:
            return "quit"
        if choice in ("b", "back"):
            if dirty:
                print("Discarded unsaved changes.")
            return "back"
        if choice in ("q", "quit", "esc"):
            if dirty:
                print("Discarded unsaved changes.")
            return "quit"
        if choice in ("s", "save"):
            _save_sidebar(enabled)
            dirty = False
            continue
        if not choice.isdigit() or not (1 <= int(choice) <= len(ids)):
            print("Unrecognized input.")
            continue
        cid = ids[int(choice) - 1]
        if cid in enabled:
            enabled.remove(cid)
        else:
            enabled.append(cid)
        dirty = True


def _save_sidebar(enabled: List[str]) -> None:
    backup = herdr_config.write_enabled(enabled)
    check = herdr.config_check()
    if check is None:
        print("Saved. (herdr CLI not found; open a new pane to see the change.)")
        return
    if "ok" in check.lower() and "error" not in check.lower():
        if herdr.reload_config():
            print("Saved and reloaded herdr. The sidebar updates now.")
        else:
            print("Saved. Config valid but reload failed; it applies on next launch.")
        return
    # Invalid config -> roll back from the backup so herdr is never left broken.
    print("  ! herdr rejected the config:\n{}".format(check))
    if backup and os.path.isfile(backup):
        import shutil

        shutil.copy2(backup, herdr_config.herdr_config_path())
        print("  Rolled back to {}".format(backup))


def main(argv) -> int:
    if "--show" in argv:
        show(config.load_config())
        return 0
    if sys.stdin is None or not sys.stdin.isatty():
        show(config.load_config())
        return 0
    try:
        return main_menu()
    except KeyboardInterrupt:
        print()
        return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
