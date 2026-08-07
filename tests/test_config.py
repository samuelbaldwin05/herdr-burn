"""Tests for the config layer (Milestone 4): defaults, round-trip, coercion.

Pure and offline. Exercises the flat-TOML reader/writer that must work on Python
3.8+ (no tomllib) as well as 3.11+ (tomllib present).
"""
import os
import sys
import tempfile
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, os.pardir, "src"))

import config  # noqa: E402


class ConfigTestCase(unittest.TestCase):
    def test_missing_file_returns_defaults(self):
        cfg = config.load_config(os.path.join(_HERE, "does-not-exist.toml"))
        self.assertEqual(cfg["mode"], config.DEFAULTS["mode"])
        self.assertEqual(cfg, dict(config.DEFAULTS))

    def test_round_trip_preserves_values(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config.toml")
            cfg = dict(config.DEFAULTS)
            cfg["mode"] = "quota"
            cfg["pane_ceiling_usd"] = 12.5
            cfg["plan_limit_tokens"] = 250000
            cfg["show_dollars"] = False
            cfg["show_plan_pct"] = True
            cfg["pricing_table"] = ""
            config.save_config(cfg, path)
            loaded = config.load_config(path)
            self.assertEqual(loaded["mode"], "quota")
            self.assertAlmostEqual(loaded["pane_ceiling_usd"], 12.5)
            self.assertEqual(loaded["plan_limit_tokens"], 250000)
            self.assertFalse(loaded["show_dollars"])
            self.assertTrue(loaded["show_plan_pct"])

    def test_mode_preset_flips_toggles(self):
        cfg = dict(config.DEFAULTS)
        cfg["mode"] = "quota"
        config.apply_mode_preset(cfg)
        self.assertFalse(cfg["show_dollars"])
        self.assertTrue(cfg["show_plan_pct"])
        cfg["mode"] = "api"
        config.apply_mode_preset(cfg)
        self.assertTrue(cfg["show_dollars"])
        self.assertFalse(cfg["show_plan_pct"])

    def test_types_are_coerced_from_strings(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config.toml")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write('mode = "api"\n')
                fh.write("pane_ceiling_usd = 3\n")  # int on disk -> float
                fh.write("ttl_ms = 20000\n")
                fh.write("notify = false\n")
            cfg = config.load_config(path)
            self.assertIsInstance(cfg["pane_ceiling_usd"], float)
            self.assertEqual(cfg["ttl_ms"], 20000)
            self.assertIs(cfg["notify"], False)

    def test_mini_parser_handles_comments_and_quotes(self):
        text = (
            "# a comment\n"
            'mode = "quota"   # inline comment\n'
            "\n"
            "[ignored_section]\n"
            "pricing_table = '/tmp/rates.json'\n"
        )
        parsed = config._mini_parse(text)
        self.assertEqual(parsed["mode"], "quota")
        self.assertEqual(parsed["pricing_table"], "/tmp/rates.json")

    def test_unknown_keys_on_disk_are_ignored(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "config.toml")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write('mode = "api"\nbogus_key = 1\n')
            cfg = config.load_config(path)
            self.assertNotIn("bogus_key", cfg)
            self.assertEqual(cfg["mode"], "api")

    def test_state_and_config_dirs_prefer_env(self):
        old = dict(os.environ)
        try:
            os.environ["HERDR_PLUGIN_CONFIG_DIR"] = os.path.join("x", "cfg")
            os.environ["HERDR_PLUGIN_STATE_DIR"] = os.path.join("x", "state")
            self.assertTrue(config.config_dir().endswith(os.path.join("x", "cfg")))
            self.assertTrue(config.state_dir().endswith(os.path.join("x", "state")))
        finally:
            os.environ.clear()
            os.environ.update(old)


if __name__ == "__main__":
    unittest.main(verbosity=2)
