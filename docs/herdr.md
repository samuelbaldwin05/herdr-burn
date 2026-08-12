# The herdr host

Reference for how herdr actually behaves, so we stop re-deriving it. `CLAUDE.md`
carries the short version you need in every session; this file is the detail you
only need when you are touching the herdr boundary (`src/herdr.py`,
`herdr-plugin.toml`, `src/workspace.py`, sidebar rendering, or the installer).

Everything below was verified against a live install:

```
herdr 0.8.0-preview.2026-08-04-d78e3d3b5126
```

**The installed binary is the authority, not this file.** herdr is a preview
line and the CLI moves. Re-verify with `herdr --help`, then print a command
group by running it bare (`herdr pane`, `herdr workspace`). Do not probe a
mutating nested command by omitting arguments: `herdr workspace create` is valid
with defaults and will execute. Do not run bare `herdr` for discovery either, it
launches or attaches the TUI.

`herdr --skill` prints herdr's own agent-facing instruction file. It is the best
single source on pane/agent/tab semantics and it ships with the binary, so it
tracks the installed version. Read it before doing anything clever with panes.

## What herdr is

A terminal workspace manager built for coding agents. It organizes terminals
into **workspaces → tabs → panes**, detects which agent is running in each pane
(Claude, Codex, Gemini, and ~20 others under
`%LOCALAPPDATA%\herdr\agent-detection\remote\`), tracks a lifecycle state per
agent (`idle`, `working`, `blocked`, `done`, `unknown`), and exposes the whole
live session over a socket API fronted by the `herdr` CLI.

For our purposes it is three things: a **process host** that injects identity
into every pane, a **display surface** we can push text onto, and a **plugin
runtime** that can launch our panes and actions.

## Environment injection: the two tiers

This is the single most load-bearing fact about the host, and getting it wrong
is what breaks this plugin.

herdr injects **two different sets** of variables into **two different kinds of
process**, and they do not overlap.

### Tier 1: every managed pane

Set in every pane herdr owns, and therefore inherited by everything you launch
there, including `claude` and any hook Claude spawns:

| Variable | Example | Notes |
|---|---|---|
| `HERDR_ENV` | `1` | The "am I inside herdr" marker. |
| `HERDR_PANE_ID` | `w1:p8` | What our attribution keys on. |
| `HERDR_TAB_ID` | `w1:t4` | |
| `HERDR_WORKSPACE_ID` | `w1` | We do not use this yet. See "Opportunities". |
| `HERDR_SOCKET_PATH` | `...\herdr.sock` | Named pipe on Windows, Unix socket elsewhere. |
| `HERDR_STARTUP_CWD` | `C:\...\Quoridor` | The cwd the *session* started in, NOT the pane's current cwd. Do not use it for project attribution. |

### Tier 2: plugin-spawned processes only

Set only for processes herdr launches from a plugin manifest (a declared action
or pane):

| Variable | Value on this machine |
|---|---|
| `HERDR_PLUGIN_CONFIG_DIR` | `%APPDATA%\herdr\plugins\config\burn` |
| `HERDR_PLUGIN_STATE_DIR` | `%LOCALAPPDATA%\herdr\plugins\burn` (inferred) |
| `HERDR_PLUGIN_ROOT` | the linked checkout |
| `HERDR_PLUGIN_ENTRYPOINT_ID` | the `id` of the pane/action from the manifest |
| `HERDR_BIN_PATH` | path to the herdr binary |

`herdr plugin config-dir <PLUGIN_ID>` prints the config dir for a plugin without
needing it installed. The state dir path is inferred from the sibling
`%LOCALAPPDATA%\herdr\plugins\burn` directory, not directly confirmed.

### Why this splits our pipeline

`report.py` runs as **Claude's statusLine hook**, which lives in a pane. It gets
tier 1 only. `workspace.py` runs as a **plugin pane**. It gets both tiers.

`config.state_dir()` and `config.config_dir()` (`src/config.py:82`, `:91`) prefer
the tier-2 variables and fall back to `~/.herdr-burn`. So the writer and the
reader resolve different directories:

| process | spawned by | resolves state dir to |
|---|---|---|
| `report.py` | Claude statusLine hook | `~/.herdr-burn/state` |
| `workspace.py` | herdr plugin pane | `%LOCALAPPDATA%\herdr\plugins\burn` |

The overlay reads an empty directory and renders "No active panes reporting
yet." while the reporter is working fine. Same split hits `config.toml` and
`wrapped.json` through `config_dir()`.

`src/herdr.py:27` already works around this for `HERDR_BIN_PATH` by falling back
to `shutil.which("herdr")`. `config.py` never got the same treatment.

The two-pane smoke test in `CLAUDE.md` cannot catch this, because it sets both
tier-2 variables by hand for both halves of the pipeline, so they always agree.
Only a live run under herdr reproduces it.

## IDs

Opaque, stable, workspace-qualified handles: workspace `w1`, tab `w1:t1`, pane
`w1:p1`. Closed tab and pane IDs are never reused. A pane moved to another
workspace gets a **new** pane ID, so a long-lived pane ID is not guaranteed
stable across a move. Parse IDs out of JSON responses, never derive them from
sidebar order.

Most commands return JSON on stdout shaped like:

```json
{"id":"cli:workspace:list","result":{"type":"workspace_list","workspaces":[...]}}
```

Server errors are JSON on stderr with exit status 1. Syntax errors exit 2.

## The metadata API: how we get text on screen

herdr has **two** display-only metadata surfaces. We currently use one.

### Pane metadata

```
herdr pane report-metadata <PANE_ID> --source <ID> [options]
```

| Option | Purpose |
|---|---|
| `--token <NAME=VALUE>` | The key/value we push. This is what `src/herdr.py:62` uses. |
| `--clear-token <NAME>` | Remove one token. |
| `--ttl-ms <N>` | Expiry. **Accepted.** See "Corrections" below. |
| `--seq <N>` | Sequence number for ordering/deduping reports. |
| `--title` / `--clear-title` | Override the pane title. |
| `--display-agent` / `--clear-display-agent` | Override the shown agent label. |
| `--state-label <STATUS=TEXT>` / `--clear-state-labels` | Relabel lifecycle states. |
| `--agent <LABEL>`, `--applies-to-source <ID>` | Not explored. |

`--source` is required and namespaces your tokens, so plugins do not clobber
each other. We use `burn`.

Read back with `herdr pane get <PANE_ID>`, tokens land under
`.result.pane.tokens`:

```json
"tokens":{"burn":"$0.82 . 502K . ctx 5% . plan 1%"}
```

### Workspace metadata

```
herdr workspace report-metadata <WORKSPACE_ID> --source <ID> --token <NAME=VALUE>
```

Same `--source` / `--token` / `--clear-token` / `--seq` / `--ttl-ms` shape, minus
the pane-specific title and agent flags. Verified working: pushing to `w1` and
reading back with `herdr workspace get w1` shows the token under
`.result.workspace.tokens`.

**We never call this.** `src/herdr.py` has no workspace-metadata function. That
matters, see "Opportunities".

## Sidebar rendering: a pushed token is not a visible token

Pushing metadata only stores it. It renders **only** where a row template
references it as `$name`. Two independent template sets, configured in
`%APPDATA%\herdr\config.toml`:

### Agent rows (the per-pane list)

```toml
[ui.sidebar.agents]
row_gap = 0
rows = [["state_icon", "workspace", "tab"], ["agent"]]

[ui.sidebar.agents.rows_by_agent]
claude = [["state_icon", "tab"], ["$burn"]]
```

Built-ins: `state_icon`, `state_text`, `workspace`, `tab`, `pane`, `agent`,
`terminal_title`, `terminal_title_stripped`. Custom values from **pane** metadata
use `$name`. `rows_by_agent` overrides `rows` for a matching canonical agent ID.

### Space rows (the workspace list)

```toml
[ui.sidebar.spaces]
row_gap = 0
rows = [["state_icon", "workspace"], ["branch", "git_status"]]
```

Built-ins: `state_icon`, `state_text`, `workspace`, `branch`, `git_status`.
Custom values from **workspace** metadata use `$name`.

These are the two lists in the sidebar, and they draw from different metadata
surfaces. A `$burn` token pushed to a pane will never appear on a space row.

Tokens can be styled inline:

```toml
{ token = "workspace", fg = "#89b4fa", bold = true, dim = false }
```

Foregrounds accept strict `#RGB`/`#RRGGBB`. Omitted fields keep the contextual
default.

Note `herdr config check` validates the file but does **not** tell you a `$token`
is unreferenced or never pushed. A misspelled token name fails silently.

## Plugins

### Lifecycle

```
herdr plugin link <PATH>        # local checkout, --enabled / --disabled
herdr plugin unlink <PLUGIN_ID>   # id, not a path, despite what --help says
herdr plugin install <GITHUB>   # from GitHub
herdr plugin uninstall <PLUGIN_ID|OWNER/REPO>   # no -y flag
herdr plugin enable / disable
herdr plugin list
herdr plugin config-dir <PLUGIN_ID>
herdr plugin action list
herdr plugin action invoke <PLUGIN_ID>.<ACTION_ID>
herdr plugin pane open / focus / close
herdr plugin log                # alias: logs. First stop when a pane won't open.
```

Registration lives in `%APPDATA%\herdr\.plugins.lock`. An empty lock file means
nothing is registered, regardless of whether `plugins/config/<id>` dirs exist
from a previous link. `herdr plugin action list` returning `{"actions":[]}`
confirms nothing is registered.

There is **no** `[plugins]` section in `herdr --default-config`. Plugins are
managed entirely through the CLI.

### Manifest

See `herdr-plugin.toml` in the repo root for our declarations. Key constraints:

- `command` is an **argv array**, no shell expansion.
- Commands are relative to the plugin root.
- Plugins **cannot** declare key bindings. Users bind keys themselves in herdr's
  `config.toml`. The four `[[keys.command]]` types are `popup`, `pane`, `shell`,
  and `plugin_action` — there is **no** `plugin_pane` type, so an action binds as
  `type = "plugin_action"` / `command = "burn.setup"`, while a pane has to be
  opened with `type = "shell"` running
  `herdr plugin pane open --plugin burn --entrypoint workspace`. The README
  documents both; the manifest only declares the targets.
- `min_herdr_version` must be **plain semver**. A prerelease string is rejected
  outright (`invalid_plugin_min_herdr_version`, "must be a semantic version like
  0.8.0"), which makes the plugin uninstallable — `"0.8.0-preview"` was our bug,
  not a safeguard. `"0.8.0"` does **not** lock out the preview line: linking this
  manifest on 0.8.0-preview.2026-08-04 succeeds.
- Item-level `platforms` overrides the top-level list, but two entries **cannot**
  share an id (`duplicate_plugin_action_id` / `duplicate_plugin_pane_id`). That
  is why the `python3` / `python` split needs `-windows`-suffixed ids. Both
  halves stay visible in `herdr plugin action list`; the gate is at invoke time
  (`platform_unsupported`).
- Panes take `placement` (`popup`, `overlay`), plus `width` / `height`.
- Open a pane with `herdr plugin pane open --plugin <ID> --entrypoint <ID>`;
  `--placement` accepts `overlay`, `split`, `tab`, `zoomed` (not `popup`).

## What herdr does not give us

- **No per-agent-message event.** This is why cost updates ride Claude's
  `statusLine` hook instead of a herdr subscription. Nothing in the CLI surfaces
  a "Claude produced a message" hook.
- **No way to POST a notification.** `herdr notification` only has `show`.
  `src/herdr.py:95` is correctly a no-op stub. Threshold crossings surface
  through the badge marker (`!` / `!!`) instead.
- **No cost or token data of its own.** herdr knows agent lifecycle state, not
  spend. All numbers are ours.

## Corrections to existing code comments

Two things in the repo are now wrong against 0.8.0-preview.2026-08-04:

1. **`src/herdr.py:71` says "there is no `--ttl-ms`".** It exists on both `pane
   report-metadata` and `workspace report-metadata`, and is accepted without
   error. `config.py:45` marks `ttl_ms` "(reserved)" as a result. It could be
   wired up.
2. **`src/herdr.py:14` calls `notify` and `list_panes` "NOT yet verified".**
   `notify` is confirmed impossible (no POST subcommand). `pane list` is
   confirmed to exist, though our `--json` flag usage is still unverified since
   the CLI already returns JSON by default.

Neither is a bug today. Both are stale comments that will mislead the next
person.

## Opportunities this research opened

Recorded, not implemented. Judge them on their own merits.

- **Workspace-level badge.** `herdr workspace report-metadata` plus
  `[ui.sidebar.spaces].rows` would put the workspace burn total directly in the
  sidebar as a live badge, instead of only inside an overlay pane you have to
  open. This is arguably the feature the plugin is named after, and the host
  supports it today. Would need a workspace-metadata wrapper in `src/herdr.py`
  and a writer that aggregates panes by `HERDR_WORKSPACE_ID`.
- **`HERDR_WORKSPACE_ID` for grouping.** It is already in tier 1, so `report.py`
  can read it for free and stamp each pane state file with its workspace. That
  is the prerequisite for the point above, and it also lets the overlay group by
  workspace rather than lumping every pane together.
- **`--ttl-ms` for self-expiring badges.** Would let a dead pane's badge clear
  itself instead of relying on the overlay's `stale_after_ms` filter.
- **`--state-label`** could relabel Claude's lifecycle states with cost
  information.

## Re-verifying all of this

```powershell
herdr --version
herdr --skill                              # herdr's own agent instructions
herdr --default-config                     # full config schema with comments
herdr api schema --json                    # socket API schema (protocol 19)
herdr api snapshot                         # live session state
Get-ChildItem Env: | Where-Object Name -like "HERDR*"
herdr workspace list
herdr pane get $env:HERDR_PANE_ID
herdr plugin list
herdr plugin log
```

Metadata probes are safe and reversible. They are invisible unless a row
template references the token, and `--clear-token` removes them:

```powershell
herdr workspace report-metadata w1 --source probe --token "x=TEST"
herdr workspace get w1
herdr workspace report-metadata w1 --source probe --clear-token x
```
