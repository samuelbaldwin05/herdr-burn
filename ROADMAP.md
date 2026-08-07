# Roadmap

## v0.1 (in progress)

- [x] M0 — repo scaffold + verified manifest schema
- [x] M1 — JSONL parser + pricing engine (pure, offline, tested)
- [x] M2 — pane-attribution reporter + notes (design proven offline; live
  `HERDR_PANE_ID` inheritance still to confirm at M7 — see `docs/attribution.md`)
- [x] M3 — reversible statusLine install / uninstall actions
- [x] M4 — config file + settings popup (api / quota / auto modes)
- [x] M5 — workspace-total burn overlay
- [x] M6 — thresholds, polish, docs
- [ ] M7 — end-to-end verification (checklist written in `docs/verify.md`; must be
  run live by a human against a real herdr — not yet executed)

## Explicitly out of scope for v0.1

These are deliberately deferred, not forgotten:

- **Historical charts / time-series.** v0.1 shows current burn only.
- **Browser dashboard.** Terminal surfaces only.
- **Non-Claude agents.** herdr detects many agents; herdr-burn prices Claude Code
  transcripts only.
- **Multi-machine aggregation.** Single machine, single `~/.claude/`.

## Known hard problems to revisit

- **Plan auto-detection (API vs Max/Pro).** Whether a reliable *local* signal
  exists is unproven; v0.1 falls back to a configured default and says so.
- **Quota-window math for Max mode.** The real rolling-limit shape depends on the
  user's plan; v0.1 approximates and surfaces the assumption.
- **cache-read vs cache-write pricing.** Easy to swap; guarded by a dedicated test.
