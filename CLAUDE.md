# CLAUDE.md

Guidance for working in this repo. For user-facing docs see `README.md`; for
scope and milestone status see `ROADMAP.md`; for the attribution design see
`docs/attribution.md`.

## What this project is

**herdr-burn** is a plugin for [herdr](https://herdr.dev) (an AI-agent-aware
terminal) that shows **live Claude Code cost / quota per pane**, plus a
**workspace-total overlay** that sums every pane and ranks them by spend.

- **Per-pane badge** in the herdr sidebar — `$1.42 · 340K` (API mode) or
  `42% · 340K` (quota mode).
- **Workspace overlay** — ranks all panes by burn. No single-session tool can
  show this; it is the reason the plugin exists.
- **Settings popup** — a terminal UI to pick cost mode and thresholds.

The goal is an **honest, local, approximate** spend signal: enough to compare
panes and catch runaway sessions, never billed to the cent.

### Non-negotiable principles

1. **Everything is local. No network calls, ever.** Cost comes from local token
   counts × a static rate table. If you ever reach for `http`/`requests`/`socket`
   to a remote host, stop — that breaks the core promise.
2. **Never guess a dollar figure.** Unknown models report `n/a`, never an
   invented price. Approximations (e.g. cache-write) are surfaced as estimates,
   not presented as fact.
3. **Never crash Claude Code's status line.** `report.py` runs on every assistant
   message via Claude's `statusLine` hook; `main()` swallows every exception and
   exits 0 with a safe fallback. Preserve that contract.
4. **No third-party dependencies.** Standard library only, Python 3.8+.

## Architecture

Data flows one direction: **transcript → parse → price → report → (pane badge +
state file) → workspace overlay**.

| File | Role |
|------|------|
| `src/parse.py` | Reads Claude's session JSONL, normalizes assistant records to token counts, dedupes re-emitted messages. Pure/offline. |
| `src/cost.py` | Prices normalized records against `pricing/rates.json`. Pure/offline. |
| `src/report.py` | The `statusLine` reporter — the load-bearing piece. Prices the current session, formats the badge, pushes it to the pane, writes per-pane state. |
| `src/config.py` | Load/save/defaults for the flat-TOML config; path helpers. |
| `src/herdr.py` | Best-effort wrapper around the herdr CLI (via `$HERDR_BIN_PATH`). |
| `src/install_statusline.py` | Reversible, idempotent install of the reporter into `~/.claude/settings.json`. The `burn.setup` / `burn.teardown` actions. |
| `src/settings_tui.py` | The settings popup pane. |
| `src/workspace.py` | The workspace-total overlay pane. |
| `pricing/rates.json` | USD-per-million-tokens rate table, matched by model-name substring. |
| `herdr-plugin.toml` | Plugin manifest: declares actions and panes. |

### Key design decisions (and why)

- **Cost updates ride Claude's `statusLine` hook, not a herdr event.** herdr has
  no per-Claude-message event, so `burn.setup` installs a reporter into
  `~/.claude/settings.json`. Claude runs it on every assistant message.
- **Pane attribution uses two injected identifiers — no heuristics.** Claude
  hands us `transcript_path` on stdin (*which session*); herdr sets
  `HERDR_PANE_ID` in the environment (*which pane*). Both come from their
  respective hosts, so there is nothing to guess. Distinct panes ⇒ distinct
  `HERDR_PANE_ID` ⇒ distinct state files ⇒ distinct badges. This is the
  load-bearing risk; read `docs/attribution.md` before touching `report.py`.
- **The installer is safe and reversible.** It backs up `settings.json`, is
  idempotent (a marker key prevents double-wrapping), and supports *tee mode*:
  if you already have a `statusLine`, ours wraps it and still prints its output.
  `burn.teardown` restores the prior state.
- **Data-driven pricing, tiers kept separate.** Rates live in JSON. Cache-write
  is split into 5-minute and 1-hour tiers with **different rates** — pricing them
  with one number is the classic bug this repo explicitly guards against.
- **API and quota panes are never summed together.** Dollars and quota-percent
  are different units; the overlay keeps two ranked blocks with separate totals.
- **Config/state never live in the plugin root.** They go under
  `$HERDR_PLUGIN_CONFIG_DIR` / `$HERDR_PLUGIN_STATE_DIR` (herdr injects these;
  tests fall back to `~/.herdr-burn`). The plugin root is a managed checkout
  replaced on reinstall.
- **Python 3.8+ with a TOML fallback.** `tomllib` (3.11+) is used when present;
  otherwise a tiny built-in parser handles the deliberately-flat config schema.

## Testing

> **End-to-end testing is the priority here.** The pure logic is well covered by
> unit tests, but the *point* of this plugin is multi-pane attribution and the
> Claude↔herdr wiring — none of which a unit test exercises. When verifying a
> change, run the end-to-end flow first and treat it as the real bar; the unit
> tests are a fast pre-check, not the finish line.

### 1. End-to-end (do this first)

**(a) Offline two-pane smoke run.** Drives the real pipeline
(`report.py` → per-pane state files → `workspace.py`) with fixture transcripts
and fake pane ids — no herdr or Claude Code required. This is the fastest way to
prove attribution end-to-end.

PowerShell (primary shell):

```powershell
Set-Location "C:\Users\samba\OneDrive\Desktop\PersonalProjects\herdr-burn"
$tmp = Join-Path $env:TEMP ("burn-e2e-" + [guid]::NewGuid())
$env:HERDR_PLUGIN_CONFIG_DIR = Join-Path $tmp "cfg"
$env:HERDR_PLUGIN_STATE_DIR  = Join-Path $tmp "state"
$repo = (Get-Location).Path
$a = Join-Path $repo "tests\fixtures\normal.jsonl"
$b = Join-Path $repo "tests\fixtures\cache_heavy.jsonl"
$env:HERDR_PANE_ID = "paneA"; (@{session_id="s-normal";transcript_path=$a;cwd="C:\proj\alpha"} | ConvertTo-Json -Compress) | python src\report.py
$env:HERDR_PANE_ID = "paneB"; (@{session_id="s-cache"; transcript_path=$b;cwd="C:\proj\beta"}  | ConvertTo-Json -Compress) | python src\report.py
Remove-Item Env:HERDR_PANE_ID
python src\workspace.py --once
Remove-Item -Recurse -Force $tmp; Remove-Item Env:HERDR_PLUGIN_CONFIG_DIR,Env:HERDR_PLUGIN_STATE_DIR
```

Expected: paneA prints `$0.055 · 3K`, paneB prints `!! $9.75 · 2.0M`, and the
overlay ranks **paneB above paneA** with a `$9.81` total. Two files
(`paneA.json`, `paneB.json`) appear under the temp state dir. If the two panes
collapse into one, or a badge shows the wrong session's cost, attribution is
broken — that is the failure this test exists to catch. (The bash form of the
same run is in `docs/attribution.md`.)

**(b) Live verification in real herdr panes (Milestone 7).** The offline run
*sets* `HERDR_PANE_ID` by hand; the one thing only a live run can confirm is that
Claude's reporter process actually **inherits the right `HERDR_PANE_ID`** for its
pane. With the plugin installed (`herdr plugin link .` then
`herdr plugin action invoke burn.setup`):

1. Open **two** herdr panes in different projects; start `claude` in each.
2. In each pane: `echo $HERDR_PANE_ID` — confirm non-empty and **different**.
3. Send a message in each; confirm each pane's badge reflects *its own* session
   and that the state dir holds two files with different ids.

If `HERDR_PANE_ID` is empty or identical across panes inside the reporter,
**stop and report it** — do not paper over it with a heuristic. See
`docs/attribution.md` for the full checklist.

**Installer round-trip** is also end-to-end and safe to run live — it backs up
`~/.claude/settings.json` first and is fully reversible:

```powershell
python src\install_statusline.py status      # not installed
python src\install_statusline.py install      # wires reporter in (+ backup)
python src\install_statusline.py status      # installed / tee mode
python src\install_statusline.py uninstall    # restores prior state
```

### 2. Unit tests (fast pre-check)

Plain `unittest`, no pytest or config, no dependencies. From the repo root:

```powershell
python -m unittest discover -s tests -v
```

49 tests should pass. Run a single module while iterating, e.g.:

```powershell
python -m unittest tests.test_cost -v
```

Unit coverage is the **pure** logic only — parsing, pricing (including the
cache-write-tier guard), config round-trip, threshold/format math, installer
wiring, and overlay aggregation. The I/O side (stdin payloads, the pane push,
state files) is deliberately left to the end-to-end runs above.

## Conventions

- Match the surrounding style: module docstrings explain *why*, `from __future__
  import annotations`, standard library only.
- Touching pricing? Update `pricing/rates.json` (never hardcode rates) and keep
  the cache-write tiers separate.
- Touching attribution or `report.py`? Re-read `docs/attribution.md` and re-run
  the two-pane smoke test.
- Work is milestone-driven; check `ROADMAP.md` for current scope and what is
  explicitly deferred (historical charts, browser dashboard, non-Claude agents,
  multi-machine aggregation).
