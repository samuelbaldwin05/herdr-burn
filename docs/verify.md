# End-to-end verification walkthrough (Milestone 7)

This is the live acceptance checklist for herdr-burn. The pure logic is covered by
`python -m unittest discover -s tests` (offline, no herdr). The steps below need a
real herdr ≥ 0.8.0-preview and Claude Code, and must be run by a human — the build
agent cannot drive a live herdr session.

> Status: **NOT yet executed live.** Fill in the results column when you run it.

## Preconditions

- herdr ≥ 0.8.0-preview installed; `$HERDR_BIN_PATH` set inside herdr panes.
- Python 3.8+ on PATH (`python` on Windows, `python3` on Unix).
- Claude Code writing transcripts under `~/.claude/`.

## Steps

| # | Action | Expected | Result |
|---|--------|----------|--------|
| 1 | `herdr plugin link .` | plugin loads, manifest validates | |
| 2 | `herdr plugin action invoke burn.setup` (Windows: `burn.setup-windows`) | reporter wired into `~/.claude/settings.json`; a `settings.json.bak.<stamp>` appears | |
| 3 | In two panes, `echo $HERDR_PANE_ID` | two non-empty, distinct ids | |
| 4 | Start `claude` in both panes; send a message in each | each pane shows a badge (`$X · NK`); the busier pane's number is higher | |
| 5 | Inspect `<state_dir>/panes/` | two JSON files, distinct pane ids | |
| 6 | `herdr plugin pane open --plugin burn --entrypoint workspace` (Windows: `workspace-windows`) | both panes listed, ranked by burn, correct total; API and quota panes not mixed | |
| 7 | Same for `--entrypoint settings`; switch `mode` to `quota`, save | `config.toml` updated; badges switch to `NN% · NK` on next message | |
| 8 | Exceed a pane's `pane_ceiling_usd` | badge gains `!!`; one notification, not one per message | |
| 9 | `herdr plugin action invoke burn.teardown` (Windows: `burn.teardown-windows`) | `settings.json` restored (statusLine back to prior value or removed); marker gone | |
| 10 | Diff `~/.claude/settings.json` against the pre-install backup | no unintended drift | |

## If anything fails

- Attribution (steps 3–5) failing is a **STOP-and-report** event — see
  `attribution.md`. Do not ship around it.
- A broken status line must never break Claude Code: `report.py` catches all
  errors and still prints a line. If Claude's status line goes blank, capture the
  reporter's stderr and file it.
