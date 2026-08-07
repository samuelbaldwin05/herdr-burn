"""Workspace-total burn overlay (Milestone 5) — the plugin's differentiator.

No single-session tool can show this: it sums every pane and ranks them by burn.
Each ``report.py`` run writes its pane's latest report to
``$HERDR_PLUGIN_STATE_DIR/panes/<key>.json``; this overlay reads that directory,
drops stale entries, groups by cost mode, and ranks. API panes and quota panes are
NEVER summed together — dollars and quota-percent are different units — so each
mode gets its own ranked block and subtotal.

Declared as the ``burn.workspace`` overlay pane; users bind it (e.g. ``prefix+$``).
Run with ``--once`` to print once and exit (used by tests / non-interactive hosts).
"""
from __future__ import annotations

import glob
import json
import os
import sys
import time
from typing import Any, Dict, List

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config  # noqa: E402


def load_pane_reports(panes_dir: str) -> List[Dict[str, Any]]:
    reports = []
    for path in glob.glob(os.path.join(panes_dir, "*.json")):
        try:
            with open(path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            reports.append(data)
    return reports


def _label(rep: Dict[str, Any]) -> str:
    pid = rep.get("pane_id")
    cwd = rep.get("cwd")
    base = os.path.basename(cwd.rstrip("/\\")) if cwd else None
    if pid and base:
        return "{} ({})".format(pid, base)
    return str(pid or base or rep.get("session_id") or "?")


def aggregate(
    reports: List[Dict[str, Any]], now: float, stale_after_ms: int
) -> Dict[str, Any]:
    """Group fresh pane reports by mode and rank them.

    Returns ``{"api": {...}, "quota": {...}, "stale": n}``. API panes rank by
    dollars desc; quota panes by window tokens desc. The two groups are kept
    strictly separate — no cross-unit summing.
    """
    cutoff = now - stale_after_ms / 1000.0
    api: List[Dict[str, Any]] = []
    quota: List[Dict[str, Any]] = []
    stale = 0
    for rep in reports:
        ts = rep.get("ts")
        if not isinstance(ts, (int, float)) or ts < cutoff:
            stale += 1
            continue
        row = {
            "label": _label(rep),
            "dollars": rep.get("dollars"),
            "tok_total": rep.get("tok_total", 0),
            "window_tokens": rep.get("window_tokens", 0),
            "pct": rep.get("plan_pct"),
            "level": rep.get("level", "ok"),
        }
        if rep.get("mode") == "quota":
            quota.append(row)
        else:
            api.append(row)

    api.sort(key=lambda r: (r["dollars"] or 0.0), reverse=True)
    quota.sort(key=lambda r: (r["window_tokens"] or 0), reverse=True)

    api_total = sum(r["dollars"] for r in api if r["dollars"] is not None)
    api_has_priced = any(r["dollars"] is not None for r in api)
    quota_tokens = sum(r["window_tokens"] or 0 for r in quota)

    return {
        "api": {
            "rows": api,
            "total_dollars": api_total if api_has_priced else None,
            "count": len(api),
        },
        "quota": {
            "rows": quota,
            "total_tokens": quota_tokens,
            "count": len(quota),
        },
        "stale": stale,
    }


def _fmt_dollars(d):
    if d is None:
        return "n/a"
    if d < 0.10:
        return "${:.3f}".format(d)
    return "${:,.2f}".format(d)


def _fmt_tokens(n):
    n = int(n or 0)
    if n < 1000:
        return str(n)
    if n < 1_000_000:
        return "{}K".format(round(n / 1000))
    return "{:.1f}M".format(n / 1_000_000)


def _mark(level):
    return {"crit": "!!", "warn": "! ", "ok": "  "}.get(level, "  ")


def render(agg: Dict[str, Any]) -> str:
    lines = ["", "  herdr-burn - workspace total", ""]
    api = agg["api"]
    if api["count"]:
        lines.append("  API panes (real $):")
        for r in api["rows"]:
            lines.append(
                "   {} {:<28} {:>10}  {}".format(
                    _mark(r["level"]),
                    r["label"],
                    _fmt_dollars(r["dollars"]),
                    _fmt_tokens(r["tok_total"]),
                )
            )
        lines.append("      {:<28} {:>10}".format("TOTAL", _fmt_dollars(api["total_dollars"])))
        lines.append("")

    quota = agg["quota"]
    if quota["count"]:
        lines.append("  Max/Pro panes (quota):")
        for r in quota["rows"]:
            pct = "{:.0f}%".format(r["pct"]) if r.get("pct") is not None else "  ?%"
            lines.append(
                "   {} {:<28} {:>6}  {}".format(
                    _mark(r["level"]), r["label"], pct, _fmt_tokens(r["window_tokens"])
                )
            )
        lines.append(
            "      {:<28} {:>6}  {}".format(
                "TOTAL", "", _fmt_tokens(quota["total_tokens"])
            )
        )
        lines.append("")

    if not api["count"] and not quota["count"]:
        lines.append("  No active panes reporting yet.")
        lines.append("  (Run burn.setup and use Claude in a herdr pane.)")
        lines.append("")

    if agg["stale"]:
        lines.append("  ({} stale pane(s) hidden)".format(agg["stale"]))
        lines.append("")
    return "\n".join(lines)


def snapshot() -> str:
    cfg = config.load_config()
    panes_dir = os.path.join(config.state_dir(), "panes")
    reports = load_pane_reports(panes_dir)
    agg = aggregate(reports, time.time(), int(cfg.get("stale_after_ms", 60000)))
    return render(agg)


def main(argv) -> int:
    once = "--once" in argv or sys.stdin is None or not sys.stdin.isatty()
    if once:
        print(snapshot())
        return 0
    # Interactive overlay: refresh until the user presses q / Enter.
    try:
        while True:
            print("\033[2J\033[H", end="")  # clear + home
            print(snapshot())
            print("  [q] close   (auto-refreshes)")
            line = sys.stdin.readline()
            if not line or line.strip().lower() == "q":
                return 0
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
