"""Pane-aware statusLine reporter — the load-bearing piece (Milestone 2).

Claude Code runs this on every assistant message via its own ``statusLine`` hook
(installed by ``install_statusline.py``). Claude passes a JSON payload on stdin
that includes ``transcript_path`` (the JSONL for *this* session) and ``session_id``
— so we never guess which transcript belongs to the pane; Claude tells us. Pane
identity comes from ``$HERDR_PANE_ID``, visible because this process runs inside
the herdr pane's process tree.

On each run we:
  1. price the current session's transcript (offline, via parse.py + cost.py),
  2. format a compact token (``$1.42 · 340K`` in API mode, ``42% · 340K`` in quota
     mode), applying warn/crit markers against the configured thresholds,
  3. push that token onto the pane with ``herdr pane report-metadata`` (only when
     ``$HERDR_PANE_ID`` is set), write a per-pane state file the workspace
     overlay reads, and re-sum this workspace's panes into a ``burn_total``
     workspace token (only when ``$HERDR_WORKSPACE_ID`` is set),
  4. print a status line to stdout — the wrapped original statusLine's output when
     one was recorded at install, otherwise our own token.

This must NEVER crash Claude Code's status line: ``main`` swallows every error and
prints a safe fallback with exit code 0.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config  # noqa: E402
import cost  # noqa: E402
import herdr  # noqa: E402
import parse  # noqa: E402
import workspace as overlay  # noqa: E402  (aggregation shared with the overlay pane)

_WRAPPED_FILENAME = "wrapped.json"


# --- pure formatting / math (unit-tested in tests/test_report.py) ------------

def humanize_tokens(n: int) -> str:
    n = int(n or 0)
    if n < 1000:
        return str(n)
    if n < 1_000_000:
        return "{}K".format(round(n / 1000))
    return "{:.1f}M".format(n / 1_000_000)


def fmt_dollars(d: Optional[float]) -> str:
    if d is None:
        return "n/a"
    if d < 0.10:
        return "${:.3f}".format(d)
    return "${:,.2f}".format(d)


def parse_ts(value: Optional[str]) -> Optional[float]:
    """ISO-8601 (with trailing ``Z``) -> epoch seconds, else None."""
    if not value or not isinstance(value, str):
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        return datetime.fromisoformat(text).timestamp()
    except ValueError:
        return None


def _rec_tokens(rec: dict) -> int:
    return (
        rec["tok_in"]
        + rec["tok_out"]
        + rec["tok_cache_read"]
        + rec["tok_cache_write"]
    )


def window_token_total(records: List[dict], hours: float, now: float) -> int:
    """Total tokens in records timestamped within the last ``hours`` of ``now``.

    Records with no parseable timestamp are counted (we cannot place them, and
    dropping them would understate a live session). ``hours <= 0`` counts all.
    """
    if hours and hours > 0:
        cutoff = now - hours * 3600.0
    else:
        cutoff = None
    total = 0
    for rec in records:
        if cutoff is not None:
            ts = parse_ts(rec.get("ts"))
            if ts is not None and ts < cutoff:
                continue
        total += _rec_tokens(rec)
    return total


def level_for(ratio: Optional[float], warn: float, crit: float) -> str:
    if ratio is None:
        return "ok"
    if ratio >= crit:
        return "crit"
    if ratio >= warn:
        return "warn"
    return "ok"


def resolve_mode(cfg: Dict[str, Any]) -> str:
    """Effective cost mode. ``auto`` falls back to ``default_mode``.

    No reliable *local* signal for API-vs-Max plan detection is known (see
    docs/attribution.md and ROADMAP), so ``detect_mode`` returns None today and
    ``auto`` always resolves to the configured default.
    """
    mode = cfg.get("mode", "auto")
    if mode in ("api", "quota"):
        return mode
    detected = detect_mode()
    if detected in ("api", "quota"):
        return detected
    default = cfg.get("default_mode", "api")
    return default if default in ("api", "quota") else "api"


def detect_mode() -> Optional[str]:
    """Attempt to detect API vs Max/Pro from local signals. None = unknown."""
    return None


def compute_report(
    summary: dict,
    cfg: Dict[str, Any],
    mode: str,
    window_tokens: int,
    context_tokens: int = 0,
    context_window: int = 0,
) -> Dict[str, Any]:
    """Turn a priced summary into the display/state record for one pane.

    Computes every metric the badge can show (dollars, tokens, context %, plan
    %). Which of them the badge renders is decided later by ``format_token``
    from the config toggles; the warn/crit ``level`` is driven by the *enabled*
    metrics so a hidden metric can't raise a marker.
    """
    warn = float(cfg.get("warn_ratio", 0.75))
    crit = float(cfg.get("crit_ratio", 1.0))
    cache_flag_ratio = float(cfg.get("cache_write_flag_ratio", 0.4))

    dollars = summary.get("dollars")

    context_pct = None
    if context_window > 0 and context_tokens:
        context_pct = 100.0 * context_tokens / context_window

    plan_pct = None
    budget = float(cfg.get("plan_limit_tokens", 0) or 0)
    if budget > 0:
        plan_pct = 100.0 * window_tokens / budget

    ceiling = float(cfg.get("pane_ceiling_usd", 0) or 0)
    dollar_ratio = dollars / ceiling if (ceiling > 0 and dollars is not None) else None

    # Level reflects only the metrics the user actually displays.
    ratios = []
    if cfg.get("show_dollars", True) and dollar_ratio is not None:
        ratios.append(dollar_ratio)
    if cfg.get("show_plan_pct", False) and plan_pct is not None:
        ratios.append(plan_pct / 100.0)
    if cfg.get("show_context_pct", False) and context_pct is not None:
        ratios.append(context_pct / 100.0)
    ratio = max(ratios) if ratios else None

    return {
        "mode": mode,
        "dollars": dollars,
        "tok_total": summary.get("tok_total", 0),
        "window_tokens": window_tokens,
        "context_pct": context_pct,
        "plan_pct": plan_pct,
        "cache_write_share": summary.get("cache_write_share", 0.0),
        "cache_write_flag": summary.get("cache_write_share", 0.0) >= cache_flag_ratio
        and bool(dollars),
        "unknown_models": summary.get("unknown_models", []),
        "ratio": ratio,
        "level": level_for(ratio, warn, crit),
    }


def format_token(report: Dict[str, Any], cfg: Dict[str, Any]) -> str:
    """Assemble the sidebar badge from the enabled components. ASCII-only.

    Order: dollars, tokens, context %, plan %. If every component is toggled
    off, fall back to the token total so the badge is never empty.
    """
    parts = []
    if cfg.get("show_dollars", True):
        parts.append(fmt_dollars(report.get("dollars")))
    if cfg.get("show_tokens", True):
        parts.append(humanize_tokens(report.get("tok_total", 0)))
    if cfg.get("show_context_pct", False):
        cp = report.get("context_pct")
        parts.append("ctx {:.0f}%".format(cp) if cp is not None else "ctx ?")
    if cfg.get("show_plan_pct", False):
        pp = report.get("plan_pct")
        parts.append("plan {:.0f}%".format(pp) if pp is not None else "plan ?")
    if not parts:
        parts.append(humanize_tokens(report.get("tok_total", 0)))
    prefix = ""
    if cfg.get("show_markers", True):
        prefix = {"crit": "!! ", "warn": "! ", "ok": ""}[report["level"]]
    return prefix + " . ".join(parts)


def format_workspace_token(agg: Dict[str, Any], cfg: Dict[str, Any]) -> str:
    """Assemble the workspace-total badge from an aggregate. ASCII-only.

    API and quota panes are NEVER summed together (dollars and quota-percent are
    different units), so each mode contributes its own ``total (count)`` chunk
    and the two are shown side by side. Returns "" when nothing is live, which
    the caller turns into a token clear rather than an empty badge.
    """
    parts = []
    api = agg.get("api", {})
    if api.get("count"):
        parts.append(
            "{} ({})".format(fmt_dollars(api.get("total_dollars")), api["count"])
        )
    quota = agg.get("quota", {})
    if quota.get("count"):
        parts.append(
            "{} ({})".format(humanize_tokens(quota.get("total_tokens")), quota["count"])
        )
    if not parts:
        return ""
    prefix = ""
    if cfg.get("show_markers", True):
        rows = list(api.get("rows", [])) + list(quota.get("rows", []))
        worst = "ok"
        order = {"ok": 0, "warn": 1, "crit": 2}
        for row in rows:
            if order.get(row.get("level", "ok"), 0) > order[worst]:
                worst = row.get("level", "ok")
        prefix = {"crit": "!! ", "warn": "! ", "ok": ""}[worst]
    return prefix + " . ".join(parts)


def last_context(records: List[dict]) -> (int, Optional[str]):
    """Prompt-side token count and model of the most recent record.

    The last assistant turn's ``input + cache_read + cache_write`` tokens are
    the size of the context that was in play, which the context-% uses.
    """
    if not records:
        return 0, None
    rec = records[-1]
    ctx = rec["tok_in"] + rec["tok_cache_read"] + rec["tok_cache_write"]
    return ctx, rec.get("model")


# --- I/O side (not unit-tested; exercised live at M7) ------------------------

def read_stdin_payload() -> (Dict[str, Any], bytes):
    """Return (parsed statusLine payload, raw bytes) from stdin, or ({}, b'')."""
    if sys.stdin is None or sys.stdin.isatty():
        return {}, b""
    try:
        raw = sys.stdin.buffer.read()
    except Exception:
        return {}, b""
    if not raw:
        return {}, b""
    try:
        return json.loads(raw.decode("utf-8", "replace")), raw
    except Exception:
        return {}, raw


def transcript_from_payload(payload: Dict[str, Any]) -> Optional[str]:
    """Prefer the ``transcript_path`` Claude hands us; else locate by session id."""
    path = payload.get("transcript_path")
    if path:
        path = os.path.expanduser(path)
        if os.path.isfile(path):
            return path
    session_id = payload.get("session_id")
    if session_id:
        return _find_transcript(session_id)
    return None


def _find_transcript(session_id: str) -> Optional[str]:
    root = parse.sessions_root()
    target = session_id + ".jsonl"
    best = None
    best_mtime = -1.0
    for dirpath, _dirs, files in os.walk(root):
        if target in files:
            full = os.path.join(dirpath, target)
            try:
                mtime = os.path.getmtime(full)
            except OSError:
                continue
            if mtime > best_mtime:
                best, best_mtime = full, mtime
    return best


def _state_key(payload: Dict[str, Any]) -> str:
    return herdr.pane_id() or payload.get("session_id") or "unknown"


def write_state(report: Dict[str, Any], payload: Dict[str, Any]) -> Optional[str]:
    """Persist this pane's latest report for the workspace overlay. Best effort."""
    key = _state_key(payload)
    panes_dir = os.path.join(config.state_dir(), "panes")
    try:
        os.makedirs(panes_dir, exist_ok=True)
    except OSError:
        return None
    model = None
    if isinstance(payload.get("model"), dict):
        model = payload["model"].get("display_name") or payload["model"].get("id")
    record = dict(report)
    record.update(
        {
            "pane_id": herdr.pane_id(),
            "workspace_id": herdr.workspace_id(),
            "session_id": payload.get("session_id"),
            "cwd": payload.get("cwd") or payload.get("workspace", {}).get("current_dir")
            if isinstance(payload.get("workspace"), dict)
            else payload.get("cwd"),
            "model": model,
            "ts": time.time(),
        }
    )
    path = os.path.join(panes_dir, _safe_filename(key) + ".json")
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(record, fh)
        os.replace(tmp, path)
    except OSError:
        return None
    return path


def _safe_filename(name: str) -> str:
    return "".join(c if c.isalnum() or c in "-_." else "_" for c in str(name))


def push_workspace_badge(cfg: Dict[str, Any]) -> Optional[str]:
    """Aggregate this workspace's panes and push the total to herdr. Best effort.

    Runs right after this pane's own state file is written, so the sum always
    includes the message that just landed. Only panes stamped with OUR
    ``HERDR_WORKSPACE_ID`` count: a second herdr workspace gets its own badge,
    and pane files written outside herdr (no workspace id) are ignored rather
    than silently folded into someone's total.

    Returns the pushed token, or None when there is nothing to push.
    """
    if not cfg.get("show_workspace_badge", True):
        return None
    wid = herdr.workspace_id()
    if not wid:
        return None
    panes_dir = os.path.join(config.state_dir(), "panes")
    reports = [
        r for r in overlay.load_pane_reports(panes_dir) if r.get("workspace_id") == wid
    ]
    agg = overlay.aggregate(
        reports, time.time(), int(cfg.get("stale_after_ms", 60000))
    )
    token = format_workspace_token(agg, cfg)
    if token:
        herdr.report_workspace_metadata(wid, "burn_total", token)
    else:
        herdr.clear_workspace_metadata(wid, "burn_total")
    return token or None


def maybe_notify(report: Dict[str, Any], prev_level: Optional[str], cfg) -> None:
    """One notification per upward threshold crossing (ok->warn->crit)."""
    if not cfg.get("notify", True):
        return
    order = {"ok": 0, "warn": 1, "crit": 2}
    now_l = report["level"]
    if order.get(now_l, 0) <= order.get(prev_level or "ok", 0):
        return
    if now_l == "crit":
        msg = "herdr-burn: pane hit its ceiling"
    elif now_l == "warn":
        msg = "herdr-burn: pane approaching its ceiling"
    else:
        return
    herdr.notify(msg, level=now_l)


def _prev_level(payload: Dict[str, Any]) -> Optional[str]:
    key = _state_key(payload)
    path = os.path.join(config.state_dir(), "panes", _safe_filename(key) + ".json")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh).get("level")
    except (OSError, ValueError):
        return None


def wrapped_command() -> Optional[str]:
    """The original statusLine command recorded at install (tee mode), if any."""
    path = os.path.join(config.config_dir(), _WRAPPED_FILENAME)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            cmd = json.load(fh).get("command")
    except (OSError, ValueError):
        return None
    return cmd or None


def run_wrapped(command: str, stdin_bytes: bytes) -> Optional[str]:
    """Run the user's original statusLine command, returning its stdout text."""
    try:
        proc = subprocess.run(
            command,
            shell=True,
            input=stdin_bytes,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=5,
            check=False,
        )
        return proc.stdout.decode("utf-8", "replace").rstrip("\n")
    except Exception:
        return None


def main() -> int:
    payload, raw = read_stdin_payload()
    fallback = ""
    try:
        cfg = config.load_config()
        prev_level = _prev_level(payload)

        transcript = transcript_from_payload(payload)
        records = (
            parse.deduplicate(parse.iter_records(transcript)) if transcript else []
        )
        table_path = cfg.get("pricing_table") or None
        rates = cost.load_rates(table_path)
        summary = cost.price_records(records, rates)

        mode = resolve_mode(cfg)
        window = window_token_total(
            records, float(cfg.get("plan_limit_window_hours", 168) or 0), time.time()
        )
        context_tokens, last_model = last_context(records)
        context_window = cost.context_window_for(last_model, rates)
        report = compute_report(
            summary, cfg, mode, window, context_tokens, context_window
        )
        token = format_token(report, cfg)
        fallback = token

        pid = herdr.pane_id()
        if pid:
            herdr.report_metadata(pid, "burn", token)
        maybe_notify(report, prev_level, cfg)
        write_state(report, payload)
        push_workspace_badge(cfg)

        inner = wrapped_command()
        if inner:
            out = run_wrapped(inner, raw)
            print(out if out is not None else token)
        else:
            print(token)
        return 0
    except Exception:
        # Never break Claude Code's status line.
        print(fallback)
        return 0


if __name__ == "__main__":
    sys.exit(main())
