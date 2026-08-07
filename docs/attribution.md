# Pane attribution — the load-bearing risk (Milestone 2)

The whole comparative-burn value proposition depends on one thing: when several
Claude Code sessions run in different herdr panes at once, each pane's cost must be
attributed to the *correct* pane. This note records the design, why it is sound,
what has been proven offline, and the one check that still needs a live herdr.

## How attribution works

Two independent identifiers, from two independent sources, meet in `report.py`:

1. **Which transcript is this?** Claude Code's `statusLine` hook passes a JSON
   payload on **stdin** that contains `transcript_path` (and `session_id`). We do
   **not** guess which JSONL belongs to the pane — Claude Code hands us the exact
   path for the session that triggered the status line. (`report.py` falls back to
   locating `~/.claude/projects/**/<session_id>.jsonl` only if `transcript_path`
   is absent.)

2. **Which pane is this?** The reporter runs inside the herdr pane's process tree,
   so it inherits `HERDR_PANE_ID` from the environment. That env var is the pane
   key we write state under and push metadata to.

Because both identifiers are injected by the respective hosts (Claude Code on
stdin, herdr in the environment) and neither is inferred, there is no heuristic to
be wrong. Distinct panes ⇒ distinct `HERDR_PANE_ID` ⇒ distinct state files ⇒
distinct pane badges.

## What is proven offline

`tests/test_report.py`, `tests/test_workspace.py`, and a two-pane smoke run
demonstrate the mechanism without herdr or Claude:

- Feeding two payloads with different `transcript_path` values while setting two
  different `HERDR_PANE_ID`s produces **two** separate files under
  `$HERDR_PLUGIN_STATE_DIR/panes/` (`paneA.json`, `paneB.json`), each with the
  cost of its own transcript.
- The workspace overlay reads those files, keeps the two panes separate, ranks
  them by burn, and never sums across cost modes.

Reproduce:

```
HERDR_PLUGIN_CONFIG_DIR=<tmp>/cfg HERDR_PLUGIN_STATE_DIR=<tmp>/state
echo '{"session_id":"s-normal","transcript_path":"<repo>/tests/fixtures/normal.jsonl","cwd":"C:\\proj\\alpha"}' \
  | HERDR_PANE_ID=paneA python src/report.py         # -> $0.055 . 3K
echo '{"session_id":"s-cache","transcript_path":"<repo>/tests/fixtures/cache_heavy.jsonl","cwd":"C:\\proj\\beta"}' \
  | HERDR_PANE_ID=paneB python src/report.py         # -> !! $9.75 . 2.0M
python src/workspace.py --once                        # ranks paneB above paneA
```

## The one assumption still to confirm live (do this at M7)

The offline test *sets* `HERDR_PANE_ID` by hand. The remaining unproven claim is
purely environmental:

> When Claude Code runs the `statusLine` reporter, does that process actually
> inherit the **right** `HERDR_PANE_ID` for the pane it is running in?

To confirm, with the plugin installed (`burn.setup`):

1. Open **two** herdr panes, start `claude` in each, in different projects.
2. In each pane run: `echo $HERDR_PANE_ID` — confirm they differ and are non-empty.
3. Send a message in each; confirm each pane's badge reflects *its own* session
   (the more expensive session shows the higher number), and that
   `$HERDR_PLUGIN_STATE_DIR/panes/` contains two files with different ids.

**If `HERDR_PANE_ID` is empty or identical across panes inside the reporter, STOP
and report** — do not paper over it with a heuristic. As of this milestone the
design is sound and proven offline; only the environment-inheritance step awaits a
live run.
