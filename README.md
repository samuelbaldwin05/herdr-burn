# herdr-burn

Live **Claude Code cost / quota per pane** in the [herdr](https://herdr.dev)
sidebar, plus a **workspace-total burn overlay** that ranks your panes by spend.

> **Status: v0.1 in development.** This README is scaffolded during Milestone 0 and
> filled in as milestones land. See [`ROADMAP.md`](ROADMAP.md) for scope.

## What it does

herdr-burn reads the JSONL transcript Claude Code writes for each session
(`~/.claude/projects/`), prices the token counts locally, and pushes a small
badge onto the pane it belongs to:

- **Per-pane badge** — `$1.42 · 340K` (API mode) or `42% · 340K` (quota mode).
- **Workspace overlay** — sums every pane, ranks by burn. No single-session tool
  can show this; it is the point of the plugin.
- **Settings popup** — a terminal UI to pick the cost mode and thresholds.

Two cost modes:

- **API mode** — real dollars = local token counts × current model rates, broken
  out by input / output / cache-read / cache-write.
- **Max / Pro (quota) mode** — no dollars (they'd be fiction); shows share of the
  rolling limit window consumed plus token volume.
- **auto** — detect where possible, else fall back to a configured default.

Everything is local. **No network calls, ever.**

## How it works (and why)

herdr has **no event that fires per Claude message** — its `[[events]]` are herdr
lifecycle only. So the per-pane update is driven by **Claude Code's own
`statusLine` hook**: `burn.setup` installs a reporter into your
`~/.claude/settings.json`. On each assistant message Claude runs the reporter,
which computes the running cost for the current session and pushes it to the pane
with `herdr pane report-metadata`. Pane identity comes from `HERDR_PANE_ID`, which
the reporter sees because it runs inside the herdr pane's process tree.

## Requirements

Declare-and-BYO — herdr does **not** install these:

- **herdr ≥ 0.8.0-preview** (schema verified against `0.8.0-preview.2026-08-04`).
- **Python 3.8+** on `PATH` as `python` (Windows) / `python3` (Unix). Used for the
  parser, pricing, reporter, and TUIs. No third-party packages required.
- **Claude Code** writing transcripts under `~/.claude/`.

## Install

```
herdr plugin install samuelbaldwin05/herdr-burn      # once published
# or, for local development:
herdr plugin link .
```

Then, from a herdr pane:

```
herdr plugin action invoke burn.setup                # installs the statusLine reporter
```

`burn.setup` backs up `~/.claude/settings.json` first and is reversible with
`burn.teardown`.

## Keybindings (add these yourself)

herdr plugins can't bind keys from their manifest — add these to your herdr
`config.toml`:

```toml
[[keys.command]]
key = "prefix+b"
type = "plugin_action"
command = "burn.settings-open"     # opens the settings popup
description = "herdr-burn: settings"

[[keys.command]]
key = "prefix+dollar"
type = "plugin_action"
command = "burn.workspace-open"    # opens the workspace burn overlay
description = "herdr-burn: workspace total"
```

_(Exact action ids for the pane-openers are finalized in Milestones 4–5.)_

## Limitations

- **Approximate.** Cost is derived from local token counts and a static rate
  table; it will not match your bill to the cent.
- **cache-write is an estimate.** Cache-write pricing/attribution is the classic
  place this kind of tool is wrong; treat it as a signal, not an invoice.
- **Single machine.** No multi-machine aggregation.
- **Badge visibility** depends on the herdr sidebar being shown; it's hidden when
  the sidebar is collapsed.
- **Unknown models show `n/a`, never a guessed dollar figure.**

## License

[MIT](LICENSE).
