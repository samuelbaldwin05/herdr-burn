"""herdr-burn configuration: load / save / defaults, plus path helpers.

The config is a small, FLAT TOML table; runtime state (per-pane reports) lives
beside it. Both default to ``~/.herdr-burn`` and are never written into the
plugin root (a managed checkout replaced on reinstall).

WHY NOT ``$HERDR_PLUGIN_CONFIG_DIR`` / ``$HERDR_PLUGIN_STATE_DIR``: herdr injects
those only into processes it spawns from the plugin manifest. Our two halves are
not both such processes. ``report.py`` runs as Claude Code's ``statusLine`` hook,
which lives in a herdr *pane* and so sees only the pane-level variables
(``HERDR_PANE_ID`` and friends); ``workspace.py`` runs as a plugin pane and sees
both tiers. Honoring the plugin dirs therefore made the writer and the reader
resolve DIFFERENT directories: the reporter wrote to ``~/.herdr-burn/state``
while the overlay read an empty ``%LOCALAPPDATA%\\herdr\\plugins\\burn`` and
rendered "No active panes reporting yet." A fixed per-user location is the only
thing both halves can agree on without herdr's help. See docs/herdr.md.

``$HERDR_BURN_CONFIG_DIR`` / ``$HERDR_BURN_STATE_DIR`` override the defaults.
They are ours, so they apply uniformly to every entry point; tests use them for
isolation.

TOML parsing must work on Python 3.8+, where ``tomllib`` does not exist. We keep
the schema flat (top-level ``key = value`` only) so a tiny built-in reader/writer
covers it with no third-party dependency; when ``tomllib`` is present (3.11+) we
use it for reading and only fall back to the mini-parser otherwise.
"""
from __future__ import annotations

import os
from typing import Any, Dict

try:  # Python 3.11+
    import tomllib  # type: ignore
except Exception:  # pragma: no cover - exercised on 3.8-3.10
    tomllib = None

CONFIG_FILENAME = "config.toml"

# Every configurable key with its default and a one-line meaning. Keeping this in
# one place lets the settings TUI enumerate fields generically.
DEFAULTS: Dict[str, Any] = {
    "mode": "auto",                 # api | quota | auto (preset that flips the toggles)
    "default_mode": "api",          # fallback when auto-detection fails
    # --- badge component toggles: pick what the sidebar badge shows ----------
    "show_dollars": True,           # e.g. $1.42
    "show_tokens": True,            # e.g. 340K  (session running total)
    "show_context_pct": False,      # e.g. ctx 34%  (share of the model context window)
    "show_plan_pct": False,         # e.g. plan 42% (share of your Max/Pro session limit)
    "show_markers": True,           # prefix "!"/"!!" when warn/crit thresholds are crossed
    "show_workspace_badge": True,   # push the workspace-total token ($burn_total) to herdr
    # --- thresholds & inputs -------------------------------------------------
    "pane_ceiling_usd": 5.0,        # per-pane dollar ceiling (drives warn/crit on $)
    "warn_ratio": 0.75,             # fraction of a ceiling/limit -> warn marker
    "crit_ratio": 1.0,              # fraction of a ceiling/limit -> crit marker
    "plan_limit_tokens": 0,         # your Max/Pro session-limit token budget; 0 = unknown
    "plan_limit_window_hours": 168.0,  # rolling window for the plan limit (168h = weekly, 24 = daily)
    "cache_write_flag_ratio": 0.4,  # flag when cache-write exceeds this share of spend
    "pricing_table": "",            # path to a custom rates.json; "" = bundled
    "rates_source_url": "",         # optional LiteLLM-style price feed for `--update-rates`; "" = use the Anthropic Models API (context only)
    "ttl_ms": 15000,                # (reserved) TTL hint for the pushed token
    "stale_after_ms": 60000,        # a pane report older than this is "stale" in the overlay
    "notify": True,                 # (reserved) notify on a threshold crossing
}

# Types used to coerce values read from disk / typed into the TUI.
_TYPES: Dict[str, type] = {k: type(v) for k, v in DEFAULTS.items()}
_TYPES["plan_limit_window_hours"] = float
_TYPES["pane_ceiling_usd"] = float
_TYPES["warn_ratio"] = float
_TYPES["crit_ratio"] = float
_TYPES["cache_write_flag_ratio"] = float

# Bool-typed keys (for the TUI's parsing and validation).
BOOL_KEYS = tuple(k for k, v in DEFAULTS.items() if isinstance(v, bool))


def apply_mode_preset(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """Flip the badge toggles to a sensible combo for ``cfg['mode']``.

    ``api``  -> show dollars + tokens (real spend).
    ``quota``-> show plan% + tokens, hide dollars (dollars are fiction on a
    subscription). ``auto`` leaves the toggles untouched. Mutates and returns
    ``cfg``; callers may still override individual toggles afterwards.
    """
    mode = cfg.get("mode", "auto")
    if mode == "api":
        cfg["show_dollars"] = True
        cfg["show_plan_pct"] = False
    elif mode == "quota":
        cfg["show_dollars"] = False
        cfg["show_plan_pct"] = True
    return cfg

VALID_MODES = ("api", "quota", "auto")


def base_dir() -> str:
    """Root for everything we own. Stable across every entry point."""
    return os.path.join(os.path.expanduser("~"), ".herdr-burn")


def config_dir() -> str:
    """Directory the user-editable config lives in."""
    return os.environ.get("HERDR_BURN_CONFIG_DIR") or base_dir()


def state_dir() -> str:
    """Directory for runtime state such as per-pane reports."""
    return os.environ.get("HERDR_BURN_STATE_DIR") or os.path.join(base_dir(), "state")


def config_path() -> str:
    return os.path.join(config_dir(), CONFIG_FILENAME)


def _coerce(key: str, value: Any) -> Any:
    """Coerce ``value`` to the declared type for ``key`` (best effort)."""
    typ = _TYPES.get(key)
    if typ is None or value is None:
        return value
    if typ is bool:
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "yes", "on")
        return bool(value)
    try:
        return typ(value)
    except (TypeError, ValueError):
        return DEFAULTS.get(key, value)


def _mini_parse(text: str) -> Dict[str, Any]:
    """Parse the flat ``key = value`` subset of TOML we emit.

    Handles strings (single/double quoted), ints, floats, and booleans, plus
    ``#`` comments and blank lines. Section headers (``[x]``) are ignored since
    the schema is flat.
    """
    out: Dict[str, Any] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or line.startswith("["):
            continue
        if "=" not in line:
            continue
        key, _, val = line.partition("=")
        key = key.strip()
        val = val.strip()
        if val[:1] in ("'", '"'):
            # Quoted string: take up to the matching close quote; anything after
            # (e.g. an inline comment) is ignored.
            quote = val[0]
            end = val.find(quote, 1)
            out[key] = val[1:end] if end != -1 else val[1:]
            continue
        # Unquoted: strip a trailing inline comment.
        if "#" in val:
            val = val.split("#", 1)[0].strip()
        low = val.lower()
        if low in ("true", "false"):
            out[key] = low == "true"
            continue
        try:
            out[key] = int(val)
            continue
        except ValueError:
            pass
        try:
            out[key] = float(val)
        except ValueError:
            out[key] = val
    return out


def load_config(path: str = None) -> Dict[str, Any]:
    """Return the effective config: defaults overlaid with any on-disk values."""
    if path is None:
        path = config_path()
    cfg = dict(DEFAULTS)
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except (FileNotFoundError, IsADirectoryError, OSError):
        return cfg
    parsed: Dict[str, Any]
    if tomllib is not None:
        try:
            parsed = tomllib.loads(data.decode("utf-8"))
        except Exception:
            parsed = _mini_parse(data.decode("utf-8", "replace"))
    else:
        parsed = _mini_parse(data.decode("utf-8", "replace"))
    for key in DEFAULTS:
        if key in parsed:
            cfg[key] = _coerce(key, parsed[key])
    return cfg


def _format_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return '"{}"'.format(value.replace('"', '\\"'))
    return str(value)


def dump_config(cfg: Dict[str, Any]) -> str:
    """Render a config dict as flat TOML text (only known keys, in schema order)."""
    lines = [
        "# herdr-burn configuration.",
        "# Edit this file directly, or run: python src/settings_tui.py",
        "",
    ]
    for key in DEFAULTS:
        value = cfg.get(key, DEFAULTS[key])
        lines.append("{} = {}".format(key, _format_value(_coerce(key, value))))
    return "\n".join(lines) + "\n"


def save_config(cfg: Dict[str, Any], path: str = None) -> str:
    """Write ``cfg`` to ``path`` (default: the injected config dir). Returns path."""
    if path is None:
        path = config_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(dump_config(cfg))
    os.replace(tmp, path)
    return path
