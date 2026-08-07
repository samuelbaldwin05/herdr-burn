"""Tests for the workspace overlay aggregation (Milestone 5).

Pure and offline: exercises grouping, ranking, staleness, and the guardrail that
dollars (API panes) and quota-percent (Max panes) are never summed together.
"""
import os
import sys
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, os.pardir, "src"))

import workspace  # noqa: E402

NOW = 1_000_000.0


def rep(pane_id, mode, ts=NOW, dollars=None, tok_total=0, window_tokens=0, pct=None, level="ok"):
    return {
        "pane_id": pane_id,
        "mode": mode,
        "ts": ts,
        "dollars": dollars,
        "tok_total": tok_total,
        "window_tokens": window_tokens,
        "plan_pct": pct,
        "level": level,
    }


class AggregateTestCase(unittest.TestCase):
    def test_groups_and_ranks_api_by_dollars(self):
        reports = [
            rep("p1", "api", dollars=1.0, tok_total=100),
            rep("p2", "api", dollars=3.0, tok_total=300),
            rep("p3", "api", dollars=2.0, tok_total=200),
        ]
        agg = workspace.aggregate(reports, NOW, 60000)
        labels = [r["label"] for r in agg["api"]["rows"]]
        self.assertEqual(labels[0], "p2")  # highest dollars first
        self.assertAlmostEqual(agg["api"]["total_dollars"], 6.0)
        self.assertEqual(agg["quota"]["count"], 0)

    def test_api_and_quota_are_not_summed_together(self):
        reports = [
            rep("p1", "api", dollars=4.0, tok_total=400),
            rep("p2", "quota", window_tokens=500_000, pct=50.0),
        ]
        agg = workspace.aggregate(reports, NOW, 60000)
        self.assertEqual(agg["api"]["count"], 1)
        self.assertEqual(agg["quota"]["count"], 1)
        self.assertAlmostEqual(agg["api"]["total_dollars"], 4.0)
        self.assertEqual(agg["quota"]["total_tokens"], 500_000)

    def test_stale_reports_are_dropped(self):
        reports = [
            rep("fresh", "api", ts=NOW, dollars=1.0),
            rep("old", "api", ts=NOW - 120.0, dollars=9.0),  # 120s old
        ]
        agg = workspace.aggregate(reports, NOW, 60000)  # 60s window
        self.assertEqual(agg["api"]["count"], 1)
        self.assertEqual(agg["stale"], 1)
        self.assertAlmostEqual(agg["api"]["total_dollars"], 1.0)

    def test_all_unknown_models_total_is_none(self):
        reports = [rep("p1", "api", dollars=None, tok_total=100)]
        agg = workspace.aggregate(reports, NOW, 60000)
        self.assertIsNone(agg["api"]["total_dollars"])

    def test_quota_ranked_by_window_tokens(self):
        reports = [
            rep("p1", "quota", window_tokens=100),
            rep("p2", "quota", window_tokens=900),
        ]
        agg = workspace.aggregate(reports, NOW, 60000)
        self.assertEqual(agg["quota"]["rows"][0]["label"], "p2")
        self.assertEqual(agg["quota"]["total_tokens"], 1000)

    def test_render_smoke(self):
        agg = workspace.aggregate(
            [rep("p1", "api", dollars=1.0, tok_total=100)], NOW, 60000
        )
        out = workspace.render(agg)
        self.assertIn("workspace total", out)
        self.assertIn("p1", out)

    def test_render_empty(self):
        out = workspace.render(workspace.aggregate([], NOW, 60000))
        self.assertIn("No active panes", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
