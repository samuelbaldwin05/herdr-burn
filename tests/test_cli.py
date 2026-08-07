"""Tests for the one-shot CLI commands: set / toggle / sidebar.

Offline: temp config/herdr dirs + herdr CLI disabled, so commands edit throwaway
files. Asserts on resulting config state and exit codes.
"""
import io
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, os.pardir, "src"))

import cli  # noqa: E402
import config  # noqa: E402
import herdr_config as hc  # noqa: E402


class QuickCommandsTestCase(unittest.TestCase):
    def setUp(self):
        self._env = dict(os.environ)
        self.tmp = tempfile.mkdtemp()
        os.environ["HOME"] = self.tmp
        os.environ["USERPROFILE"] = self.tmp
        os.environ["APPDATA"] = os.path.join(self.tmp, "AppData", "Roaming")
        os.environ["HERDR_PLUGIN_CONFIG_DIR"] = os.path.join(self.tmp, "cfg")
        os.environ["HERDR_BURN_DISABLE_CLI"] = "1"
        os.environ.pop("HERDR_BIN_PATH", None)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)

    def _run(self, *argv):
        with redirect_stdout(io.StringIO()):
            return cli.main(["herdr-burn", *argv])

    def test_toggle_flips_boolean(self):
        before = config.load_config()["show_context_pct"]
        rc = self._run("toggle", "show_context_pct")
        self.assertEqual(rc, 0)
        self.assertEqual(config.load_config()["show_context_pct"], not before)

    def test_toggle_rejects_non_boolean(self):
        self.assertEqual(self._run("toggle", "plan_limit_tokens"), 1)

    def test_set_value(self):
        rc = self._run("set", "plan_limit_tokens", "200000")
        self.assertEqual(rc, 0)
        self.assertEqual(config.load_config()["plan_limit_tokens"], 200000)

    def test_set_mode_applies_preset(self):
        rc = self._run("set", "mode", "quota")
        self.assertEqual(rc, 0)
        cfg = config.load_config()
        self.assertEqual(cfg["mode"], "quota")
        self.assertFalse(cfg["show_dollars"])   # quota preset
        self.assertTrue(cfg["show_plan_pct"])

    def test_set_unknown_key(self):
        self.assertEqual(self._run("set", "bogus", "1"), 1)

    def test_set_invalid_value(self):
        self.assertEqual(self._run("set", "mode", "banana"), 1)

    def test_sidebar_toggle(self):
        # start from a config without 'pane'
        hc.write_enabled(["state_icon", "$burn"])
        rc = self._run("sidebar", "toggle", "pane")
        self.assertEqual(rc, 0)
        self.assertIn("pane", hc.read_enabled())
        # toggling again removes it
        self._run("sidebar", "toggle", "pane")
        self.assertNotIn("pane", hc.read_enabled())

    def test_sidebar_unknown_component(self):
        self.assertEqual(self._run("sidebar", "on", "nonsense"), 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
