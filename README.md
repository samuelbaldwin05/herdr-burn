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

The reporter is **fully local — it never touches the network.** The only
networked command is the opt-in `herdr-burn --update-rates`, which you run (or
schedule) yourself to refresh the price/context table; see **Keeping rates
current** below.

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

**1. Install the plugin:**

```
herdr plugin install samuelbaldwin05/herdr-burn
```

That clones the repo into herdr's managed plugin directory and registers it. To
work from your own checkout instead, use `herdr plugin link .`.

**2. Run setup** — one command does everything (no manual TOML editing):

```
herdr plugin action invoke burn.setup            # Linux / macOS
herdr plugin action invoke burn.setup-windows    # Windows
```

Every entrypoint is declared twice because no interpreter name exists on all
three platforms: macOS and most Linux ship `python3` with no `python`, Windows
ships `python` with no `python3`. herdr rejects two entrypoints sharing an id, so
the Windows variants carry a `-windows` suffix. Invoking the wrong one is
harmless: herdr refuses it with `platform_unsupported`.

Prefer to skip the plugin loader entirely? Clone and call the CLI directly:

```
git clone https://github.com/samuelbaldwin05/herdr-burn
cd herdr-burn
python src/cli.py setup
```

Either route runs the same code. `setup` (a) wires `src/report.py` into Claude
Code's `statusLine` — backing up `~/.claude/settings.json` first — so each pane's
badge recomputes on every assistant message, and (b) programmatically adds the
`$burn` row to your herdr `config.toml`, validates it with `herdr config check`,
and reloads the server (rolling back if herdr rejects it). It is idempotent.

**3. Open a NEW Claude pane.** Claude reads its `statusLine` setting at session
start, so the badge appears in newly-started sessions.

That's it. Related commands:

```
herdr-burn doctor            # diagnose: is the reporter wired? is $burn in config? live badge?
herdr-burn teardown          # reverse setup (restore settings.json, remove $burn)
herdr-burn --settings        # choose what the badge shows + edit the sidebar layout
herdr-burn --update-rates    # refresh pricing/context (opt-in; see below)
```

(Use `python src/cli.py <command>` if `bin/` isn't on your PATH.)

The two panes open through herdr (append `-windows` to the entrypoint on
Windows):

```
herdr plugin pane open --plugin burn --entrypoint workspace   # total overlay
herdr plugin pane open --plugin burn --entrypoint settings    # settings popup
```

### Key bindings

Plugins cannot declare key bindings, so add them to your own herdr
`config.toml`. Actions bind directly; panes are not actions and herdr has no
`plugin_pane` keybind type, so open those through the CLI with `type = "shell"`:

```toml
[[keys.command]]
key = "prefix+b"
type = "plugin_action"
command = "burn.setup"          # burn.setup-windows on Windows
description = "herdr-burn: install reporter"

[[keys.command]]
key = "prefix+$"
type = "shell"
command = "herdr plugin pane open --plugin burn --entrypoint workspace"
description = "herdr-burn: workspace total"
```

## Verified herdr CLI facts (0.8.0-preview.2026-08-04)

The reporter pushes badges with the real command shape (positional pane id
first; `--source` required; token is `NAME=VALUE`; **no `--ttl-ms`**):

```
herdr pane report-metadata <PANE_ID> --source burn --token burn=<value>
```

Clear a badge with `--clear-token burn`. There is no `herdr notify` (only
`herdr notification show`), so threshold crossings surface via the `!`/`!!`
badge markers, which you can turn off in settings.

## Keeping rates current

`pricing/rates.json` holds per-model prices (USD/MTok) and context-window sizes.
Rather than hardcode and forget, refresh it with:

```
herdr-burn --update-rates
```

Two sources, in priority order:

1. **`config.rates_source_url`** — a [LiteLLM-style](https://github.com/BerriAI/litellm/blob/main/model_prices_and_context_window.json)
   `model_prices_and_context_window` JSON. Refreshes **prices and context** for
   Anthropic, OpenAI, and any other provider in the feed. Community-maintained —
   trust it at your discretion.
2. **Anthropic Models API** (when `ANTHROPIC_API_KEY` is set, and no source URL) —
   refreshes **context windows only** (`max_input_tokens`). First-party and exact.
   Anthropic publishes **no** machine-readable pricing, so prices are left as-is
   on this path and must be maintained by hand or via source (1).

Schedule it (cron / Task Scheduler / a herdr routine) for hands-off upkeep. The
reporter always reads the local file — it never fetches — so the badge stays
offline and fast.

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
