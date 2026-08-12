# CLAUDE.md

Guidance for working in this repo. For user-facing docs see `README.md`; for
scope and milestone status see `ROADMAP.md`; for the attribution design see
`docs/attribution.md`; for how the herdr host actually behaves see
`docs/herdr.md`.

## What this project is

**herdr-burn** is a plugin for [herdr](https://herdr.dev) (an AI-agent-aware
terminal) that shows **live Claude Code cost / quota per pane**, plus a
**workspace-total overlay** that sums every pane and ranks them by spend.

- **Per-pane badge** on the herdr sidebar's agent rows — `$1.42 · 340K` (API
  mode) or `42% · 340K` (quota mode).
- **Workspace-total badge** on the sidebar's space rows — `$9.81 (4)`, the sum
  of every pane in that workspace.
- **Workspace overlay** — the same totals, ranked pane by pane. No single-session
  tool can show either; that is the reason the plugin exists.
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
state file) → workspace total (badge + overlay)**.

| File | Role |
|------|------|
| `src/parse.py` | Reads Claude's session JSONL, normalizes assistant records to token counts, dedupes re-emitted messages. Pure/offline. |
| `src/cost.py` | Prices normalized records against `pricing/rates.json`. Pure/offline. |
| `src/report.py` | The `statusLine` reporter — the load-bearing piece. Prices the current session, formats the badge, pushes it to the pane, writes per-pane state, re-sums the workspace total. |
| `src/config.py` | Load/save/defaults for the flat-TOML config; path helpers. |
| `src/herdr.py` | Best-effort wrapper around the herdr CLI (via `$HERDR_BIN_PATH`). Pane *and* workspace metadata. |
| `src/herdr_config.py` | Edits herdr's own `config.toml` sidebar rows (agent rows for `$burn`, space rows for `$burn_total`). Backed up, validated, rolled back on reject. |
| `src/install_statusline.py` | Reversible, idempotent install of the reporter into `~/.claude/settings.json`. The `burn.setup` / `burn.teardown` actions. |
| `src/onboard.py` | `setup` / `teardown` / `doctor`: the whole install experience in one command. |
| `src/settings_tui.py` | The settings popup pane. |
| `src/workspace.py` | The workspace-total overlay pane, plus the `aggregate()` the reporter reuses for the badge. |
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
  are different units; the overlay keeps two ranked blocks with separate totals,
  and the workspace badge shows two chunks (`$1.50 (1) . 500K (1)`), never one
  number.
- **The workspace total is computed by the reporter, not a daemon.** After
  writing its own state file, `report.py` re-reads the pane files for its
  `HERDR_WORKSPACE_ID`, sums them, and pushes `burn_total`. No extra process, and
  the sum always includes the message that just landed. Panes with a different
  workspace id, or none at all, are excluded: leaking one workspace's spend into
  another's total is worse than showing nothing.
- **Config/state live at a fixed `~/.herdr-burn`, NOT herdr's plugin dirs.** We
  deliberately ignore `$HERDR_PLUGIN_CONFIG_DIR` / `$HERDR_PLUGIN_STATE_DIR`:
  herdr injects those only into plugin-spawned processes, and `report.py` runs
  as a Claude hook, so the writer and the reader used to resolve *different*
  directories and the overlay silently read an empty dir. A fixed per-user path
  is the only thing both halves agree on. `$HERDR_BURN_CONFIG_DIR` /
  `$HERDR_BURN_STATE_DIR` override it (ours, so they apply everywhere; tests use
  them). Never the plugin root, which is a checkout replaced on reinstall.
- **Python 3.8+ with a TOML fallback.** `tomllib` (3.11+) is used when present;
  otherwise a tiny built-in parser handles the deliberately-flat config schema.

## The herdr host

Full reference in **`docs/herdr.md`**. Read it before touching `src/herdr.py`,
`herdr-plugin.toml`, `src/workspace.py`, or anything about sidebar rendering.
The four things worth carrying into every session:

**1. The installed binary is the authority.** Verified against
`0.8.0-preview.2026-08-04`, and the preview line moves. Check with
`herdr --version`, then `herdr --help` and bare command groups (`herdr pane`).
`herdr --skill` prints herdr's own agent instructions and ships with the binary,
so it always matches what's installed. Don't run bare `herdr` to explore, it
attaches the TUI.

**2. Env injection has two tiers, and they don't overlap.**

| Tier | Where it's set | Variables |
|---|---|---|
| Every managed pane | inherited by `claude` and its hooks | `HERDR_ENV`, `HERDR_PANE_ID`, `HERDR_TAB_ID`, `HERDR_WORKSPACE_ID`, `HERDR_SOCKET_PATH`, `HERDR_STARTUP_CWD` |
| Plugin-spawned only | manifest actions and panes | `HERDR_PLUGIN_CONFIG_DIR`, `HERDR_PLUGIN_STATE_DIR`, `HERDR_PLUGIN_ROOT`, `HERDR_PLUGIN_ENTRYPOINT_ID`, `HERDR_BIN_PATH` |

`report.py` gets tier 1 only; `workspace.py` gets both. Anything both halves need
must come from tier 1 or from a fixed path, never from tier 2. That is why we
ignore the `HERDR_PLUGIN_*` dirs entirely. `HERDR_STARTUP_CWD` is the *session's*
startup cwd, not the pane's, so never use it for project attribution.

**3. Two metadata surfaces, two badges.** `herdr pane report-metadata` feeds the
agent rows (we push `burn`); `herdr workspace report-metadata` feeds the space
rows, i.e. the workspace list (we push `burn_total`). Both take
`--source <ID> --token NAME=VALUE`. Wrappers are in `src/herdr.py`.

**4. Pushing a token doesn't display it.** It renders only where a row template
references it as `$name`, in `[ui.sidebar.agents.rows_by_agent]` (pane tokens) or
`[ui.sidebar.spaces]` (workspace tokens), in herdr's own `config.toml`. A
misspelled or unreferenced token fails silently, and `herdr config check` won't
flag it. `src/herdr_config.py` owns both edits so nobody hand-edits that TOML.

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
$env:HERDR_BURN_CONFIG_DIR = Join-Path $tmp "cfg"
$env:HERDR_BURN_STATE_DIR  = Join-Path $tmp "state"
$env:HERDR_BURN_DISABLE_CLI = "1"   # no real herdr calls
$repo = (Get-Location).Path
$a = Join-Path $repo "tests\fixtures\normal.jsonl"
$b = Join-Path $repo "tests\fixtures\cache_heavy.jsonl"
$saved = $env:HERDR_PANE_ID; $env:HERDR_WORKSPACE_ID = "wTest"
$env:HERDR_PANE_ID = "paneA"; (@{session_id="s-normal";transcript_path=$a;cwd="C:\proj\alpha"} | ConvertTo-Json -Compress) | python src\report.py
$env:HERDR_PANE_ID = "paneB"; (@{session_id="s-cache"; transcript_path=$b;cwd="C:\proj\beta"}  | ConvertTo-Json -Compress) | python src\report.py
Remove-Item Env:HERDR_PANE_ID
python src\workspace.py --once
Remove-Item -Recurse -Force $tmp
Remove-Item Env:HERDR_BURN_CONFIG_DIR,Env:HERDR_BURN_STATE_DIR,Env:HERDR_BURN_DISABLE_CLI,Env:HERDR_WORKSPACE_ID
$env:HERDR_PANE_ID = $saved
```

Expected: paneA prints `$0.055 . 3K`, paneB prints `!! $9.75 . 2.0M`, and the
overlay ranks **paneB above paneA** with a `$9.81` total. Two files
(`paneA.json`, `paneB.json`) appear under the temp state dir, each stamped
`"workspace_id": "wTest"`. If the two panes collapse into one, or a badge shows
the wrong session's cost, attribution is broken — that is the failure this test
exists to catch. (The bash form of the same run is in `docs/attribution.md`.)

**(b) Live verification in real herdr panes (Milestone 7).** The offline run
*sets* `HERDR_PANE_ID` and `HERDR_WORKSPACE_ID` by hand. The things only a live
run can confirm are that Claude's reporter process actually **inherits** them for
its pane, and that the badges reach herdr. With the plugin installed
(`herdr plugin link .` then `herdr plugin action invoke burn.setup`, or
`burn.setup-windows` on Windows — see the manifest for why ids are split):

1. Open **two** herdr panes in different projects; start `claude` in each.
2. In each pane: `echo $HERDR_PANE_ID $HERDR_WORKSPACE_ID` — both non-empty, and
   the pane ids **different**.
3. Send a message in each; confirm each pane's badge reflects *its own* session
   and that the state dir holds two files with different ids.
4. `herdr pane get <PANE_ID>` shows a `burn` token;
   `herdr workspace get <WORKSPACE_ID>` shows a `burn_total` token that equals
   the sum of that workspace's panes.
5. `python src\cli.py doctor` should be all-OK and print both live values.

If `HERDR_PANE_ID` is empty or identical across panes inside the reporter,
**stop and report it** — do not paper over it with a heuristic. See
`docs/attribution.md` for the full checklist.

A workspace total that includes a pane from *another* workspace is the other
failure to watch for: `report.py` filters on `workspace_id`, and
`tests/test_e2e.py::test_workspace_totals_are_scoped_per_workspace` guards it
offline.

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

99 tests should pass. Run a single module while iterating, e.g.:

```powershell
python -m unittest tests.test_cost -v
```

Unit coverage is the **pure** logic only — parsing, pricing (including the
cache-write-tier guard), config round-trip, threshold/format math, badge and
workspace-token rendering, sidebar row composition for both sections, installer
wiring, and overlay aggregation. The I/O side (stdin payloads, the metadata
pushes) is deliberately left to the end-to-end runs above.

## Conventions

- Match the surrounding style: module docstrings explain *why*, `from __future__
  import annotations`, standard library only.
- Touching pricing? Update `pricing/rates.json` (never hardcode rates) and keep
  the cache-write tiers separate.
- Touching attribution or `report.py`? Re-read `docs/attribution.md` and re-run
  the two-pane smoke test.
- Touching the herdr boundary (`src/herdr.py`, `herdr-plugin.toml`, sidebar
  rendering)? Re-read `docs/herdr.md`, and re-verify the command shape against
  the installed binary rather than trusting the doc. Note `docs/herdr.md`
  records two stale comments in `src/herdr.py` that are wrong as of
  0.8.0-preview.2026-08-04.
- Work is milestone-driven; check `ROADMAP.md` for current scope and what is
  explicitly deferred (historical charts, browser dashboard, non-Claude agents,
  multi-machine aggregation).
