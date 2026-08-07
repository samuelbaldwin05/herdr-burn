"""Tests for the rates refresh merge logic (refresh.py).

Pure and offline: the network fetch is not exercised here; only the functions
that merge fetched data into a rates dict, which is where correctness lives.
"""
import copy
import os
import sys
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, os.pardir, "src"))

import cost  # noqa: E402
import refresh  # noqa: E402


def base_rates():
    return {
        "families": [
            {"match": "opus", "input": 5.0, "output": 25.0, "cache_read": 0.5,
             "cache_write_5m": 6.25, "cache_write_1h": 10.0, "context": 200000},
            {"match": "haiku", "input": 1.0, "output": 5.0, "cache_read": 0.1,
             "cache_write_5m": 1.25, "cache_write_1h": 2.0, "context": 200000},
        ],
        "default_context": 200000,
    }


class AnthropicModelsTestCase(unittest.TestCase):
    def test_updates_context_by_family(self):
        rates = base_rates()
        models = [
            {"id": "claude-opus-4-8", "max_input_tokens": 1000000},
            {"id": "claude-haiku-4-5", "max_input_tokens": 200000},
        ]
        changes = refresh.apply_anthropic_models(rates, models)
        opus = cost.match_family("claude-opus-4-8", rates)
        self.assertEqual(opus["context"], 1000000)
        self.assertEqual(len(changes), 1)  # only opus changed; haiku already 200000
        self.assertIn("opus", changes[0])

    def test_prices_untouched(self):
        rates = base_rates()
        before = copy.deepcopy(rates)
        refresh.apply_anthropic_models(rates, [{"id": "claude-opus-4-8", "max_input_tokens": 1000000}])
        opus = cost.match_family("claude-opus-4-8", rates)
        self.assertEqual(opus["input"], before["families"][0]["input"])
        self.assertEqual(opus["output"], before["families"][0]["output"])

    def test_unknown_model_ignored(self):
        rates = base_rates()
        changes = refresh.apply_anthropic_models(rates, [{"id": "gpt-9", "max_input_tokens": 500000}])
        self.assertEqual(changes, [])


class LiteLLMTestCase(unittest.TestCase):
    def test_per_token_costs_converted_to_per_million(self):
        rates = base_rates()
        data = {
            "claude-opus-4-8": {
                "input_cost_per_token": 6e-06,       # -> 6.0 / MTok
                "output_cost_per_token": 30e-06,     # -> 30.0 / MTok
                "cache_read_input_token_cost": 0.6e-06,
                "max_input_tokens": 1000000,
            }
        }
        refresh.apply_litellm(rates, data)
        opus = cost.match_family("claude-opus-4-8", rates)
        self.assertAlmostEqual(opus["input"], 6.0)
        self.assertAlmostEqual(opus["output"], 30.0)
        self.assertAlmostEqual(opus["cache_read"], 0.6)
        self.assertEqual(opus["context"], 1000000)

    def test_unknown_model_ignored(self):
        rates = base_rates()
        changes = refresh.apply_litellm(rates, {"gpt-9": {"input_cost_per_token": 1e-06}})
        self.assertEqual(changes, [])

    def test_no_change_when_already_current(self):
        rates = base_rates()
        data = {"claude-opus-4-8": {"input_cost_per_token": 5e-06}}  # already 5.0
        self.assertEqual(refresh.apply_litellm(rates, data), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
