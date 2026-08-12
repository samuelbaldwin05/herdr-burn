"""Tests for the herdr sidebar-layout editor (herdr_config.py).

Pure and offline: row composition/serialization plus a read/write round trip on
a temp config, including inserting into an existing section and rolling in a new
one without disturbing other keys.
"""
import os
import sys
import tempfile
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, os.pardir, "src"))

import herdr_config as hc  # noqa: E402


class ComposeTestCase(unittest.TestCase):
    def test_compose_drops_empty_rows_and_keeps_order(self):
        rows = hc.compose_rows(["state_icon", "workspace", "$burn"])
        self.assertEqual(rows, [["state_icon", "workspace"], ["$burn"]])

    def test_compose_all(self):
        rows = hc.compose_rows(hc.COMPONENT_IDS)
        self.assertEqual(
            rows,
            [
                ["state_icon", "workspace", "tab", "pane"],
                ["agent"],
                ["terminal_title_stripped"],
                ["$burn"],
            ],
        )

    def test_compose_empty(self):
        self.assertEqual(hc.compose_rows([]), [])

    def test_serialize(self):
        s = hc.serialize_rows([["state_icon", "workspace"], ["$burn"]])
        self.assertEqual(s, 'claude = [["state_icon", "workspace"], ["$burn"]]')


class SpaceRowsTestCase(unittest.TestCase):
    """The $burn_total badge on the workspace list (a separate sidebar section)."""

    def _write(self, text):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "config.toml")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)
        return p

    def test_compose_appends_and_removes(self):
        base = [["state_icon", "workspace"], ["branch", "git_status"]]
        on = hc.compose_space_rows(base, True)
        self.assertEqual(
            on, [["state_icon", "workspace"], ["branch", "git_status"], ["$burn_total"]]
        )
        self.assertEqual(hc.compose_space_rows(on, False), base)

    def test_compose_is_idempotent(self):
        base = [["state_icon"], ["$burn_total"]]
        self.assertEqual(hc.compose_space_rows(base, True), base)

    def test_compose_drops_row_emptied_by_removal(self):
        self.assertEqual(
            hc.compose_space_rows([["workspace"], ["$burn_total"]], False),
            [["workspace"]],
        )

    def test_serialize(self):
        self.assertEqual(
            hc.serialize_space_rows([["state_icon"], ["$burn_total"]]),
            'rows = [["state_icon"], ["$burn_total"]]',
        )

    def test_write_creates_section_with_herdr_defaults(self):
        p = self._write('[theme]\nname = "catppuccin"\n')
        hc.write_space_burn(True, p)
        with open(p, encoding="utf-8") as fh:
            out = fh.read()
        self.assertIn("[ui.sidebar.spaces]", out)
        self.assertIn('"$burn_total"', out)
        # never silently drop herdr's defaults off the user's workspace list
        self.assertIn('"branch"', out)
        self.assertIn('name = "catppuccin"', out)

    @unittest.skipIf(hc.tomllib is None, "tomllib needed to read back")
    def test_round_trip_preserves_user_rows(self):
        p = self._write(
            "[ui.sidebar.spaces]\n"
            'rows = [["workspace"], ["git_status"]]\n'
            "[ui.toast]\n"
            'delivery = "off"\n'
        )
        hc.write_space_burn(True, p)
        self.assertTrue(hc.space_burn_enabled(p))
        self.assertEqual(
            hc.read_space_rows(p), [["workspace"], ["git_status"], ["$burn_total"]]
        )
        hc.write_space_burn(False, p)
        self.assertFalse(hc.space_burn_enabled(p))
        self.assertEqual(hc.read_space_rows(p), [["workspace"], ["git_status"]])
        with open(p, encoding="utf-8") as fh:
            self.assertIn('delivery = "off"', fh.read())  # later section untouched

    def test_missing_file_reports_defaults_and_disabled(self):
        p = os.path.join(tempfile.mkdtemp(), "nope.toml")
        self.assertEqual(hc.read_space_rows(p), hc.DEFAULT_SPACE_ROWS)
        self.assertFalse(hc.space_burn_enabled(p))


class RoundTripTestCase(unittest.TestCase):
    def _write(self, text):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "config.toml")
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(text)
        return p

    def test_insert_new_section_preserves_other_keys(self):
        p = self._write('[theme]\nname = "catppuccin"\n')
        hc.write_enabled(["agent", "$burn"], p)
        with open(p, encoding="utf-8") as fh:
            out = fh.read()
        self.assertIn('name = "catppuccin"', out)
        self.assertIn("[ui.sidebar.agents.rows_by_agent]", out)
        self.assertIn('claude = [["agent"], ["$burn"]]', out)

    def test_replace_existing_claude_line(self):
        p = self._write(
            "[ui.sidebar.agents.rows_by_agent]\n"
            'claude = [["state_icon"], ["agent"]]\n'
            "[ui.toast]\n"
            'delivery = "off"\n'
        )
        hc.write_enabled(["$burn"], p)
        with open(p, encoding="utf-8") as fh:
            out = fh.read()
        self.assertIn('claude = [["$burn"]]', out)
        self.assertNotIn('claude = [["state_icon"], ["agent"]]', out)
        self.assertIn('delivery = "off"', out)  # later section untouched
        # exactly one claude line
        self.assertEqual(sum(1 for ln in out.splitlines() if ln.strip().startswith("claude")), 1)

    @unittest.skipIf(hc.tomllib is None, "tomllib needed to read back")
    def test_read_enabled_round_trip(self):
        p = self._write("")
        hc.write_enabled(["workspace", "$burn"], p)
        self.assertEqual(hc.read_enabled(p), ["workspace", "$burn"])

    def test_read_enabled_missing_file_is_default(self):
        self.assertEqual(
            hc.read_enabled(os.path.join(tempfile.mkdtemp(), "nope.toml")),
            hc.DEFAULT_ENABLED,
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
