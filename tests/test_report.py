"""Tests for the reporter's pure logic (Milestone 2 / 6).

Pure and offline: formatting, timestamp/window math, threshold levels, mode
resolution, and token rendering. The I/O side (stdin payload, pane push, state
files) is verified live at Milestone 7, not here.
"""
import os
import sys
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, os.pardir, "src"))

import config  # noqa: E402
import report  # noqa: E402


def cfg(**over):
    c = dict(config.DEFAULTS)
    c.update(over)
    return c


def agg(api_rows=(), quota_rows=(), total_dollars=None, total_tokens=0):
    """Build a workspace.aggregate()-shaped dict without touching disk."""
    return {
        "api": {
            "rows": list(api_rows),
            "total_dollars": total_dollars,
            "count": len(api_rows),
        },
        "quota": {
            "rows": list(quota_rows),
            "total_tokens": total_tokens,
            "count": len(quota_rows),
        },
        "stale": 0,
    }


class WorkspaceTokenTestCase(unittest.TestCase):
    """The workspace-total badge pushed as the $burn_total token."""

    def test_api_only(self):
        a = agg(api_rows=[{"level": "ok"}, {"level": "ok"}], total_dollars=9.81)
        self.assertEqual(report.format_workspace_token(a, cfg()), "$9.81 (2)")

    def test_quota_only(self):
        a = agg(quota_rows=[{"level": "ok"}], total_tokens=2_000_000)
        self.assertEqual(report.format_workspace_token(a, cfg()), "2.0M (1)")

    def test_api_and_quota_are_never_summed(self):
        # Dollars and quota tokens are different units: two chunks, not one number.
        a = agg(
            api_rows=[{"level": "ok"}],
            quota_rows=[{"level": "ok"}],
            total_dollars=1.50,
            total_tokens=500_000,
        )
        self.assertEqual(report.format_workspace_token(a, cfg()), "$1.50 (1) . 500K (1)")

    def test_marker_reflects_worst_pane(self):
        a = agg(api_rows=[{"level": "ok"}, {"level": "crit"}], total_dollars=12.0)
        self.assertEqual(report.format_workspace_token(a, cfg()), "!! $12.00 (2)")
        a = agg(api_rows=[{"level": "warn"}], total_dollars=4.0)
        self.assertEqual(report.format_workspace_token(a, cfg()), "! $4.00 (1)")

    def test_marker_can_be_disabled(self):
        a = agg(api_rows=[{"level": "crit"}], total_dollars=12.0)
        self.assertEqual(
            report.format_workspace_token(a, cfg(show_markers=False)), "$12.00 (1)"
        )

    def test_unpriced_total_is_na_not_zero(self):
        a = agg(api_rows=[{"level": "ok"}], total_dollars=None)
        self.assertEqual(report.format_workspace_token(a, cfg()), "n/a (1)")

    def test_empty_is_blank_so_caller_clears(self):
        self.assertEqual(report.format_workspace_token(agg(), cfg()), "")


class FormatTestCase(unittest.TestCase):
    def test_humanize_tokens(self):
        self.assertEqual(report.humanize_tokens(0), "0")
        self.assertEqual(report.humanize_tokens(999), "999")
        self.assertEqual(report.humanize_tokens(340000), "340K")
        self.assertEqual(report.humanize_tokens(1_250_000), "1.2M")

    def test_fmt_dollars(self):
        self.assertEqual(report.fmt_dollars(None), "n/a")
        self.assertEqual(report.fmt_dollars(0.055), "$0.055")
        self.assertEqual(report.fmt_dollars(1.4), "$1.40")
        self.assertEqual(report.fmt_dollars(1234.5), "$1,234.50")

    def test_parse_ts_handles_zulu(self):
        self.assertIsNotNone(report.parse_ts("2026-08-06T22:04:59.795Z"))
        self.assertIsNone(report.parse_ts("not-a-date"))
        self.assertIsNone(report.parse_ts(None))


class WindowTestCase(unittest.TestCase):
    def _rec(self, ts, tok=100):
        return {
            "ts": ts,
            "tok_in": tok,
            "tok_out": 0,
            "tok_cache_read": 0,
            "tok_cache_write": 0,
        }

    def test_window_excludes_old_records(self):
        now = report.parse_ts("2026-08-06T12:00:00Z")
        recs = [
            self._rec("2026-08-06T11:30:00Z", 100),  # 30 min ago -> in
            self._rec("2026-08-06T05:00:00Z", 500),  # 7 h ago    -> out
        ]
        self.assertEqual(report.window_token_total(recs, 5.0, now), 100)

    def test_zero_hours_counts_all(self):
        now = report.parse_ts("2026-08-06T12:00:00Z")
        recs = [self._rec("2026-08-01T00:00:00Z", 42)]
        self.assertEqual(report.window_token_total(recs, 0, now), 42)

    def test_unparseable_ts_is_counted(self):
        now = report.parse_ts("2026-08-06T12:00:00Z")
        self.assertEqual(report.window_token_total([self._rec(None, 7)], 5.0, now), 7)


class LevelTestCase(unittest.TestCase):
    def test_level_boundaries(self):
        self.assertEqual(report.level_for(None, 0.75, 1.0), "ok")
        self.assertEqual(report.level_for(0.5, 0.75, 1.0), "ok")
        self.assertEqual(report.level_for(0.75, 0.75, 1.0), "warn")
        self.assertEqual(report.level_for(1.0, 0.75, 1.0), "crit")
        self.assertEqual(report.level_for(2.0, 0.75, 1.0), "crit")


class ModeTestCase(unittest.TestCase):
    def test_explicit_mode_wins(self):
        self.assertEqual(report.resolve_mode(cfg(mode="quota")), "quota")
        self.assertEqual(report.resolve_mode(cfg(mode="api")), "api")

    def test_auto_falls_back_to_default(self):
        # No local detection signal exists yet, so auto -> default_mode.
        self.assertEqual(report.resolve_mode(cfg(mode="auto", default_mode="quota")), "quota")
        self.assertEqual(report.resolve_mode(cfg(mode="auto", default_mode="api")), "api")


class ComputeTestCase(unittest.TestCase):
    def _summary(self, dollars, tok_total=1000, cache_share=0.0):
        return {
            "dollars": dollars,
            "tok_total": tok_total,
            "cache_write_share": cache_share,
            "unknown_models": [],
        }

    def test_api_ratio_and_level(self):
        c = cfg(pane_ceiling_usd=5.0)
        rep = report.compute_report(self._summary(4.0), c, "api", 0)
        self.assertAlmostEqual(rep["ratio"], 0.8)
        self.assertEqual(rep["level"], "warn")
        self.assertEqual(report.format_token(rep, c), "! $4.00 . 1K")

    def test_api_over_ceiling_is_crit(self):
        c = cfg(pane_ceiling_usd=5.0)
        rep = report.compute_report(self._summary(6.0, tok_total=1_250_000), c, "api", 0)
        self.assertEqual(rep["level"], "crit")
        self.assertEqual(report.format_token(rep, c), "!! $6.00 . 1.2M")

    def test_api_unknown_model_shows_na(self):
        c = cfg(pane_ceiling_usd=5.0)
        rep = report.compute_report(self._summary(None, tok_total=1000), c, "api", 0)
        self.assertIsNone(rep["ratio"])
        self.assertEqual(rep["level"], "ok")
        self.assertEqual(report.format_token(rep, c), "n/a . 1K")

    def test_plan_pct(self):
        c = cfg(plan_limit_tokens=1_000_000, show_dollars=False, show_plan_pct=True)
        rep = report.compute_report(self._summary(None, tok_total=420_000), c, "quota", 420_000)
        self.assertAlmostEqual(rep["plan_pct"], 42.0)
        self.assertEqual(report.format_token(rep, c), "420K . plan 42%")

    def test_plan_pct_unknown_budget(self):
        c = cfg(plan_limit_tokens=0, show_dollars=False, show_plan_pct=True)
        rep = report.compute_report(self._summary(None, tok_total=340_000), c, "quota", 340_000)
        self.assertIsNone(rep["plan_pct"])
        self.assertEqual(report.format_token(rep, c), "340K . plan ?")

    def test_context_pct(self):
        c = cfg(show_context_pct=True)
        # 68000 of a 200000-token window = 34%
        rep = report.compute_report(
            self._summary(1.0, tok_total=68_000), c, "api", 0,
            context_tokens=68_000, context_window=200_000,
        )
        self.assertAlmostEqual(rep["context_pct"], 34.0)
        self.assertEqual(report.format_token(rep, c), "$1.00 . 68K . ctx 34%")

    def test_all_toggles_off_falls_back_to_tokens(self):
        c = cfg(show_dollars=False, show_tokens=False, show_context_pct=False,
                show_plan_pct=False)
        rep = report.compute_report(self._summary(1.0, tok_total=5000), c, "api", 0)
        self.assertEqual(report.format_token(rep, c), "5K")

    def test_hidden_metric_does_not_raise_marker(self):
        # dollars over ceiling but show_dollars off -> no crit marker.
        c = cfg(pane_ceiling_usd=5.0, show_dollars=False, show_tokens=True)
        rep = report.compute_report(self._summary(9.0, tok_total=1000), c, "api", 0)
        self.assertEqual(rep["level"], "ok")
        self.assertEqual(report.format_token(rep, c), "1K")

    def test_markers_off_drops_prefix(self):
        c = cfg(pane_ceiling_usd=5.0, show_markers=False)
        rep = report.compute_report(self._summary(9.0, tok_total=1000), c, "api", 0)
        self.assertEqual(rep["level"], "crit")  # still crit internally
        self.assertEqual(report.format_token(rep, c), "$9.00 . 1K")  # but no "!!"

    def test_cache_write_flag(self):
        rep = report.compute_report(
            self._summary(9.0, cache_share=0.5), cfg(cache_write_flag_ratio=0.4), "api", 0
        )
        self.assertTrue(rep["cache_write_flag"])
        rep2 = report.compute_report(
            self._summary(9.0, cache_share=0.1), cfg(cache_write_flag_ratio=0.4), "api", 0
        )
        self.assertFalse(rep2["cache_write_flag"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
