"""Tests for the reversible statusLine installer (Milestone 3).

Pure and offline: redirects HOME and the plugin config dir at a temp location so
install / idempotency / tee-wrapping / uninstall can be exercised without touching
the real ~/.claude/settings.json.
"""
import json
import os
import sys
import tempfile
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, os.pardir, "src"))

import install_statusline as inst  # noqa: E402


class InstallTestCase(unittest.TestCase):
    def setUp(self):
        self._env = dict(os.environ)
        self.tmp = tempfile.mkdtemp()
        # Redirect ~ for both posix and nt expanduser resolution.
        os.environ["HOME"] = self.tmp
        os.environ["USERPROFILE"] = self.tmp
        os.environ.pop("HOMEDRIVE", None)
        os.environ.pop("HOMEPATH", None)
        os.environ["HERDR_PLUGIN_CONFIG_DIR"] = os.path.join(self.tmp, "cfg")

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)

    def _settings(self):
        with open(inst.claude_settings_path(), "r", encoding="utf-8") as fh:
            return json.load(fh)

    def _write_settings(self, data):
        path = inst.claude_settings_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)

    def test_fresh_install(self):
        inst.install()
        s = self._settings()
        self.assertEqual(s["statusLine"]["command"], inst.reporter_command())
        self.assertIn(inst.MARKER, s)
        self.assertIsNone(s[inst.MARKER]["wrapped"])

    def test_install_is_idempotent(self):
        inst.install()
        first = self._settings()
        inst.install()  # second run must not double-wrap
        second = self._settings()
        self.assertEqual(first["statusLine"], second["statusLine"])
        self.assertEqual(first[inst.MARKER]["wrapped"], second[inst.MARKER]["wrapped"])

    def test_uninstall_when_no_prior_statusline(self):
        inst.install()
        inst.uninstall()
        s = self._settings()
        self.assertNotIn(inst.MARKER, s)
        self.assertNotIn("statusLine", s)

    def test_tee_mode_preserves_and_restores_existing(self):
        self._write_settings(
            {"statusLine": {"type": "command", "command": "mybar.sh"}, "other": 1}
        )
        inst.install()
        s = self._settings()
        self.assertEqual(s["statusLine"]["command"], inst.reporter_command())
        self.assertEqual(s[inst.MARKER]["wrapped"], "mybar.sh")
        # wrapped command recorded for report.py to tee
        wrapped_file = os.path.join(os.environ["HERDR_PLUGIN_CONFIG_DIR"], "wrapped.json")
        self.assertTrue(os.path.isfile(wrapped_file))

        inst.uninstall()
        s = self._settings()
        self.assertEqual(s["statusLine"]["command"], "mybar.sh")
        self.assertNotIn(inst.MARKER, s)
        self.assertEqual(s["other"], 1)  # unrelated keys untouched
        self.assertFalse(os.path.isfile(wrapped_file))

    def test_uninstall_noop_when_not_installed(self):
        self._write_settings({"statusLine": {"command": "mybar.sh"}})
        inst.uninstall()  # not ours -> leave it alone
        s = self._settings()
        self.assertEqual(s["statusLine"]["command"], "mybar.sh")


if __name__ == "__main__":
    unittest.main(verbosity=2)
