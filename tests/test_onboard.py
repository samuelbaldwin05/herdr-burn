"""Tests for the setup / teardown / doctor commands (onboard.py).

Offline: redirects HOME + APPDATA + the herdr-burn dirs to temp locations and
disables real herdr CLI calls, so setup/teardown edit throwaway copies of
settings.json and herdr config.toml. Assertions are on resulting file state,
mirroring test_install / test_e2e.
"""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, os.pardir, "src"))

import install_statusline as inst  # noqa: E402
import onboard  # noqa: E402


class OnboardTestCase(unittest.TestCase):
    def setUp(self):
        self._env = dict(os.environ)
        self.tmp = tempfile.mkdtemp()
        os.environ["HOME"] = self.tmp
        os.environ["USERPROFILE"] = self.tmp
        os.environ.pop("HOMEDRIVE", None)
        os.environ.pop("HOMEPATH", None)
        os.environ["APPDATA"] = os.path.join(self.tmp, "AppData", "Roaming")
        os.environ["HERDR_BURN_CONFIG_DIR"] = os.path.join(self.tmp, "cfg")
        os.environ["HERDR_BURN_STATE_DIR"] = os.path.join(self.tmp, "state")
        os.environ["HERDR_BURN_DISABLE_CLI"] = "1"  # no real herdr calls
        os.environ.pop("HERDR_BIN_PATH", None)
        os.environ.pop("HERDR_PANE_ID", None)
        # Claude Code must look installed.
        os.makedirs(os.path.join(self.tmp, ".claude"), exist_ok=True)
        # Pre-write a herdr config whose Claude row lacks $burn.
        self.herdr_cfg = os.path.join(self.tmp, "AppData", "Roaming", "herdr", "config.toml")
        os.makedirs(os.path.dirname(self.herdr_cfg), exist_ok=True)
        with open(self.herdr_cfg, "w", encoding="utf-8") as fh:
            fh.write(
                '[theme]\nname = "catppuccin"\n\n'
                "[ui.sidebar.agents.rows_by_agent]\n"
                'claude = [["state_icon"], ["agent"]]\n'
            )

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)

    def _run(self, fn):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = fn()
        return rc, buf.getvalue()

    def _settings(self):
        with open(inst.claude_settings_path(), encoding="utf-8") as fh:
            return json.load(fh)

    def _herdr_text(self):
        with open(self.herdr_cfg, encoding="utf-8") as fh:
            return fh.read()

    def test_setup_wires_reporter_and_sidebar(self):
        rc, _ = self._run(onboard.setup)
        self.assertEqual(rc, 0)
        # statusLine reporter installed
        self.assertIn(inst.MARKER, self._settings())
        # $burn added to the sidebar without dropping existing components
        text = self._herdr_text()
        self.assertIn('"$burn"', text)
        self.assertIn("state_icon", text)
        self.assertIn('name = "catppuccin"', text)  # unrelated config preserved

    def test_setup_wires_workspace_total_row(self):
        # The two badges live in different sidebar sections and must both land.
        self._run(onboard.setup)
        text = self._herdr_text()
        self.assertIn("[ui.sidebar.spaces]", text)
        self.assertIn('"$burn_total"', text)
        # herdr's default space components are preserved, not replaced
        self.assertIn('"branch"', text)
        self.assertIn('"git_status"', text)

    def test_setup_is_idempotent(self):
        self._run(onboard.setup)
        rc, _ = self._run(onboard.setup)  # second run
        self.assertEqual(rc, 0)
        text = self._herdr_text()
        # quoted forms: bare "$burn" is a substring of "$burn_total"
        self.assertEqual(text.count('"$burn"'), 1)
        self.assertEqual(text.count('"$burn_total"'), 1)

    def test_teardown_reverses_setup(self):
        self._run(onboard.setup)
        rc, _ = self._run(onboard.teardown)
        self.assertEqual(rc, 0)
        self.assertNotIn(inst.MARKER, self._settings())
        text = self._herdr_text()
        self.assertNotIn('"$burn"', text)
        self.assertNotIn('"$burn_total"', text)
        self.assertIn('"branch"', text)  # user's other space components survive

    def test_setup_aborts_without_claude(self):
        import shutil

        shutil.rmtree(os.path.join(self.tmp, ".claude"))
        rc, out = self._run(onboard.setup)
        self.assertEqual(rc, 1)
        self.assertIn("MISSING", out)

    def test_doctor_healthy_after_setup(self):
        self._run(onboard.setup)
        rc, out = self._run(onboard.doctor)
        self.assertEqual(rc, 0)
        self.assertIn("Healthy", out)

    def test_doctor_flags_missing_install(self):
        rc, out = self._run(onboard.doctor)  # nothing installed yet
        self.assertEqual(rc, 1)
        self.assertIn("FAIL", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
