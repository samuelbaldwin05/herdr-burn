"""End-to-end integration test (offline mirror of the Milestone 7 walkthrough).

Drives the *real* modules through the whole flow without a live herdr or Claude:

    install -> two panes report (report.py as a subprocess, per pane) ->
    workspace overlay aggregates & ranks -> settings save/reload -> teardown.

herdr is absent (``HERDR_BIN_PATH`` unset), so the pane push is a no-op and the
reporter falls back to writing per-pane state files -- which is exactly what the
overlay consumes. This exercises stdin parsing, pricing, state I/O, config, and
the installer together. The parts that genuinely need a live herdr (that the
reporter inherits the correct HERDR_PANE_ID) remain a human step in docs/verify.md.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.join(_HERE, os.pardir)
_SRC = os.path.join(_ROOT, "src")
sys.path.insert(0, _SRC)

import config  # noqa: E402
import install_statusline as inst  # noqa: E402
import workspace  # noqa: E402

FIXTURES = os.path.join(_HERE, "fixtures")
REPORT_PY = os.path.join(_SRC, "report.py")


class EndToEndTestCase(unittest.TestCase):
    def setUp(self):
        self._env = dict(os.environ)
        self.tmp = tempfile.mkdtemp()
        self.cfg_dir = os.path.join(self.tmp, "cfg")
        self.state_dir = os.path.join(self.tmp, "state")
        # Redirect ~ (Claude settings) and the herdr-injected dirs at temp paths.
        os.environ["HOME"] = self.tmp
        os.environ["USERPROFILE"] = self.tmp
        os.environ.pop("HOMEDRIVE", None)
        os.environ.pop("HOMEPATH", None)
        os.environ["HERDR_PLUGIN_CONFIG_DIR"] = self.cfg_dir
        os.environ["HERDR_PLUGIN_STATE_DIR"] = self.state_dir
        # No live herdr: pane push must be a silent no-op.
        os.environ.pop("HERDR_BIN_PATH", None)
        os.environ.pop("HERDR_PANE_ID", None)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)

    def _run_report(self, pane_id, fixture, cwd):
        env = dict(os.environ)
        env["HERDR_PANE_ID"] = pane_id
        env["HERDR_BURN_DISABLE_CLI"] = "1"  # keep hermetic: no real herdr calls
        payload = {
            "session_id": "s-" + pane_id,
            "transcript_path": os.path.join(FIXTURES, fixture),
            "cwd": cwd,
        }
        proc = subprocess.run(
            [sys.executable, REPORT_PY],
            input=json.dumps(payload).encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr.decode("utf-8", "replace"))
        return proc.stdout.decode("utf-8", "replace").strip()

    def test_full_flow(self):
        # 1. install wires the reporter into ~/.claude/settings.json
        inst.install()
        with open(inst.claude_settings_path(), encoding="utf-8") as fh:
            settings = json.load(fh)
        self.assertIn(inst.MARKER, settings)
        self.assertEqual(settings["statusLine"]["command"], inst.reporter_command())

        # 2. two panes report (default config -> API mode via auto->api)
        badge_a = self._run_report("paneA", "normal.jsonl", "/proj/alpha")
        badge_b = self._run_report("paneB", "cache_heavy.jsonl", "/proj/beta")
        self.assertEqual(badge_a, "$0.055 . 3K")
        self.assertTrue(badge_b.startswith("!!"))  # over default $5 ceiling -> crit

        # 3. two distinct state files exist
        panes_dir = os.path.join(self.state_dir, "panes")
        files = sorted(os.listdir(panes_dir))
        self.assertEqual(files, ["paneA.json", "paneB.json"])

        # 4. workspace overlay aggregates and ranks by burn (B before A)
        reports = workspace.load_pane_reports(panes_dir)
        agg = workspace.aggregate(reports, now=_now(reports), stale_after_ms=10_000_000)
        self.assertEqual(agg["api"]["count"], 2)
        self.assertEqual(agg["quota"]["count"], 0)
        self.assertTrue(agg["api"]["rows"][0]["label"].startswith("paneB"))
        self.assertAlmostEqual(agg["api"]["total_dollars"], 0.055 + 9.753, places=6)

        # 5. settings: switch to quota preset, save, reload
        cfg = config.load_config()
        cfg["mode"] = "quota"
        config.apply_mode_preset(cfg)          # dollars off, plan% on
        cfg["plan_limit_tokens"] = 6000
        cfg["plan_limit_window_hours"] = 0     # count all records regardless of age
        config.save_config(cfg)
        reloaded = config.load_config()
        self.assertEqual(reloaded["mode"], "quota")
        self.assertFalse(reloaded["show_dollars"])
        self.assertTrue(reloaded["show_plan_pct"])

        # ... and a fresh report now renders a plan-limit badge (3000/6000 = 50%)
        badge_q = self._run_report("paneA", "normal.jsonl", "/proj/alpha")
        self.assertEqual(badge_q, "3K . plan 50%")

        # 6. teardown restores settings (no prior statusLine -> removed)
        inst.uninstall()
        with open(inst.claude_settings_path(), encoding="utf-8") as fh:
            restored = json.load(fh)
        self.assertNotIn(inst.MARKER, restored)
        self.assertNotIn("statusLine", restored)


def _now(reports):
    # Anchor "now" at the newest report so nothing is considered stale.
    return max((r.get("ts", 0) for r in reports), default=0) + 1


if __name__ == "__main__":
    unittest.main(verbosity=2)
