"""Safe, reversible install of the herdr-burn reporter into Claude Code.

Claude Code has no per-message herdr event, so per-pane cost updates ride Claude's
own ``statusLine`` hook in ``~/.claude/settings.json``. This installer wires our
reporter in without clobbering an existing status line:

  * no existing statusLine  -> install ours directly;
  * existing statusLine      -> tee mode: ours becomes the statusLine command and
    the user's original command is recorded so ``report.py`` runs it and prints
    ITS output (the user keeps their status line; our pane push happens silently).

It is idempotent (a second install does not double-wrap), backs the settings file
up first, and ``uninstall`` restores the prior state. Exposed as the ``burn.setup``
/ ``burn.teardown`` herdr actions.

Usage:  python src/install_statusline.py [install|uninstall|status]
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import time
from typing import Any, Dict, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config  # noqa: E402

MARKER = "_herdrBurn"  # our private key inside settings.json
_WRAPPED_FILENAME = "wrapped.json"


def claude_settings_path() -> str:
    return os.path.join(os.path.expanduser("~"), ".claude", "settings.json")


def plugin_root() -> str:
    env = os.environ.get("HERDR_PLUGIN_ROOT")
    if env:
        return env
    # src/ -> repo root
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def python_exe() -> str:
    """Absolute interpreter path, so Claude can run us from any cwd."""
    return sys.executable or ("python" if os.name == "nt" else "python3")


def reporter_command() -> str:
    """The shell command Claude Code will run as its statusLine."""
    report_py = os.path.join(plugin_root(), "src", "report.py")
    return '"{}" "{}"'.format(python_exe(), report_py)


def _load_settings(path: str) -> Dict[str, Any]:
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except ValueError:
        raise SystemExit(
            "ERROR: {} is not valid JSON; refusing to touch it. Fix or remove "
            "it and re-run.".format(path)
        )


def _write_settings(path: str, data: Dict[str, Any]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
        fh.write("\n")
    os.replace(tmp, path)


def _backup(path: str) -> Optional[str]:
    if not os.path.isfile(path):
        return None
    stamp = time.strftime("%Y%m%d-%H%M%S")
    dest = "{}.bak.{}".format(path, stamp)
    shutil.copy2(path, dest)
    return dest


def _record_wrapped(command: Optional[str]) -> None:
    """Persist (or clear) the wrapped original statusLine command for report.py."""
    path = os.path.join(config.config_dir(), _WRAPPED_FILENAME)
    if command is None:
        try:
            os.remove(path)
        except OSError:
            pass
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"command": command}, fh)
    os.replace(tmp, path)


def _existing_command(status_line: Any) -> Optional[str]:
    if isinstance(status_line, dict):
        cmd = status_line.get("command")
        return cmd or None
    if isinstance(status_line, str):
        return status_line or None
    return None


def install() -> int:
    path = claude_settings_path()
    settings = _load_settings(path)

    if MARKER in settings:
        print("herdr-burn already installed (idempotent no-op).")
        return 0

    backup = _backup(path)
    ours = reporter_command()
    existing = _existing_command(settings.get("statusLine"))

    if existing and existing != ours:
        wrapped = existing
        _record_wrapped(existing)
        print("Tee mode: preserving your existing statusLine.")
    else:
        wrapped = None
        _record_wrapped(None)

    settings["statusLine"] = {"type": "command", "command": ours, "padding": 0}
    settings[MARKER] = {
        "version": "0.1.0",
        "wrapped": wrapped,
        "backup": backup,
        "installed_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
    }
    _write_settings(path, settings)

    print("Installed herdr-burn reporter into {}".format(path))
    if backup:
        print("Backup written to {}".format(backup))
    return 0


def uninstall() -> int:
    path = claude_settings_path()
    settings = _load_settings(path)

    meta = settings.get(MARKER)
    if not isinstance(meta, dict):
        print("herdr-burn is not installed (nothing to do).")
        return 0

    _backup(path)  # snapshot the wired state before we undo it
    wrapped = meta.get("wrapped")

    if wrapped:
        settings["statusLine"] = {"type": "command", "command": wrapped, "padding": 0}
    else:
        settings.pop("statusLine", None)
    settings.pop(MARKER, None)
    _write_settings(path, settings)
    _record_wrapped(None)

    print("Uninstalled herdr-burn reporter from {}".format(path))
    if wrapped:
        print("Restored your previous statusLine command.")
    return 0


def status() -> int:
    path = claude_settings_path()
    settings = _load_settings(path)
    meta = settings.get(MARKER)
    if isinstance(meta, dict):
        print("installed (since {})".format(meta.get("installed_at", "?")))
        if meta.get("wrapped"):
            print("  tee mode, wrapping: {}".format(meta["wrapped"]))
    else:
        print("not installed")
    return 0


def main(argv) -> int:
    action = argv[1] if len(argv) > 1 else "status"
    if action == "install":
        return install()
    if action == "uninstall":
        return uninstall()
    if action == "status":
        return status()
    print("usage: install_statusline.py [install|uninstall|status]")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
