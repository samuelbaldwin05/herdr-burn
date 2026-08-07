"""Tests for the JSONL parser and pricing engine (Milestone 1).

Pure and offline: exercises src/parse.py and src/cost.py against committed
synthetic fixtures with hand-computed dollar expectations. Run with either:

    python -m unittest discover -s tests
    python -m pytest tests
"""
import os
import sys
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.join(_HERE, os.pardir)
sys.path.insert(0, os.path.join(_ROOT, "src"))

import parse  # noqa: E402
import cost  # noqa: E402

FIXTURES = os.path.join(_HERE, "fixtures")


def fixture(name):
    return os.path.join(FIXTURES, name)


class RatesTestCase(unittest.TestCase):
    def setUp(self):
        self.rates = cost.load_rates()

    def test_opus_family_matches_bare_id(self):
        fam = cost.match_family("claude-opus-4-8", self.rates)
        self.assertIsNotNone(fam)
        self.assertEqual(fam["match"], "opus")

    def test_fable_is_not_matched_as_opus(self):
        fam = cost.match_family("claude-fable-5", self.rates)
        self.assertEqual(fam["match"], "fable")

    def test_unknown_model_has_no_family(self):
        self.assertIsNone(cost.match_family("gpt-9", self.rates))
        self.assertIsNone(cost.match_family(None, self.rates))

    def test_cache_read_and_write_rates_are_not_equal(self):
        # Guards against a rates.json edit that collapses the distinct cache
        # tiers into one number.
        opus = cost.match_family("claude-opus-4-8", self.rates)
        self.assertNotEqual(opus["cache_read"], opus["cache_write_5m"])
        self.assertNotEqual(opus["cache_write_5m"], opus["cache_write_1h"])
        self.assertLess(opus["cache_read"], opus["cache_write_5m"])
        self.assertLess(opus["cache_write_5m"], opus["cache_write_1h"])


class ParseTestCase(unittest.TestCase):
    def test_skips_non_assistant_records(self):
        recs = list(parse.iter_records(fixture("normal.jsonl")))
        self.assertEqual(len(recs), 1)
        rec = recs[0]
        self.assertEqual(rec["model"], "claude-opus-4-8")
        self.assertEqual(rec["tok_in"], 1000)
        self.assertEqual(rec["tok_out"], 2000)
        self.assertEqual(rec["session_id"], "s-normal")

    def test_empty_file_yields_nothing(self):
        self.assertEqual(list(parse.iter_records(fixture("empty.jsonl"))), [])

    def test_missing_file_yields_nothing(self):
        self.assertEqual(list(parse.iter_records(fixture("nope.jsonl"))), [])

    def test_null_and_missing_tokens_become_zero(self):
        recs = list(parse.iter_records(fixture("null_tokens.jsonl")))
        # Three assistant records (one with null usage fields, one with empty
        # usage, one with no usage at all -> dropped); malformed line skipped.
        self.assertEqual(len(recs), 2)
        for rec in recs:
            self.assertEqual(rec["tok_in"], 0)
            self.assertEqual(rec["tok_out"], 0)
            self.assertEqual(rec["tok_cache_read"], 0)
            self.assertEqual(rec["tok_cache_write"], 0)

    def test_cache_creation_tier_split_is_preserved(self):
        rec = list(parse.iter_records(fixture("cache_heavy.jsonl")))[0]
        self.assertEqual(rec["tok_cache_write_5m"], 200000)
        self.assertEqual(rec["tok_cache_write_1h"], 800000)
        self.assertEqual(rec["tok_cache_write"], 1000000)
        self.assertEqual(rec["tok_cache_read"], 1000000)

    def test_deduplicate_drops_repeated_message_id(self):
        recs = list(parse.iter_records(fixture("duplicates.jsonl")))
        self.assertEqual(len(recs), 3)
        deduped = parse.deduplicate(recs)
        self.assertEqual(len(deduped), 2)


class CostTestCase(unittest.TestCase):
    def setUp(self):
        self.rates = cost.load_rates()

    def _price(self, name):
        recs = parse.deduplicate(parse.iter_records(fixture(name)))
        return cost.price_records(recs, self.rates)

    def test_normal_session_exact_dollars(self):
        # opus: 1000 in * $5/1e6 + 2000 out * $25/1e6 = 0.005 + 0.05 = 0.055
        summary = self._price("normal.jsonl")
        self.assertAlmostEqual(summary["dollars"], 0.055, places=9)
        self.assertEqual(summary["tok_total"], 3000)
        self.assertAlmostEqual(summary["by_bucket"]["input"], 0.005, places=9)
        self.assertAlmostEqual(summary["by_bucket"]["output"], 0.05, places=9)
        self.assertEqual(summary["priced_count"], 1)
        self.assertEqual(summary["unknown_models"], [])

    def test_cache_heavy_exact_dollars_and_tier_pricing(self):
        # input   100 * 5   /1e6 = 0.0005
        # output  100 * 25  /1e6 = 0.0025
        # read    1e6 * 0.5 /1e6 = 0.5
        # write5m 2e5 * 6.25/1e6 = 1.25
        # write1h 8e5 * 10  /1e6 = 8.0   -> cache_write = 9.25
        # total = 9.753
        summary = self._price("cache_heavy.jsonl")
        self.assertAlmostEqual(summary["by_bucket"]["cache_read"], 0.5, places=9)
        self.assertAlmostEqual(summary["by_bucket"]["cache_write"], 9.25, places=9)
        self.assertAlmostEqual(summary["dollars"], 9.753, places=9)
        # If cache-read and cache-write rates were swapped these two would flip.
        self.assertGreater(
            summary["by_bucket"]["cache_write"], summary["by_bucket"]["cache_read"]
        )
        self.assertAlmostEqual(
            summary["cache_write_share"], 9.25 / 9.753, places=9
        )

    def test_unknown_model_is_na_not_guessed(self):
        summary = self._price("unknown_model.jsonl")
        self.assertIsNone(summary["dollars"])
        self.assertEqual(summary["priced_count"], 0)
        self.assertEqual(summary["unknown_models"], ["claude-zeta-9-20991231"])
        self.assertEqual(summary["unknown_tokens"], 1000)

    def test_null_tokens_price_to_zero_not_none(self):
        summary = self._price("null_tokens.jsonl")
        # Records were priced (known model) but every token count is zero.
        self.assertEqual(summary["priced_count"], 2)
        self.assertEqual(summary["dollars"], 0.0)
        self.assertEqual(summary["tok_total"], 0)

    def test_empty_session_dollars_is_none(self):
        summary = self._price("empty.jsonl")
        self.assertIsNone(summary["dollars"])
        self.assertEqual(summary["tok_total"], 0)
        self.assertEqual(summary["priced_count"], 0)

    def test_swapped_5m_1h_rates_would_change_total(self):
        # Independent guard: reprice cache_heavy with the 5m/1h write rates
        # swapped and confirm the total differs -- i.e. the tiers are not
        # interchangeable in the engine.
        import copy

        swapped = copy.deepcopy(self.rates)
        for fam in swapped["families"]:
            fam["cache_write_5m"], fam["cache_write_1h"] = (
                fam["cache_write_1h"],
                fam["cache_write_5m"],
            )
        recs = list(parse.iter_records(fixture("cache_heavy.jsonl")))
        good = cost.price_records(recs, self.rates)["dollars"]
        bad = cost.price_records(recs, swapped)["dollars"]
        self.assertNotAlmostEqual(good, bad, places=6)


if __name__ == "__main__":
    unittest.main(verbosity=2)
