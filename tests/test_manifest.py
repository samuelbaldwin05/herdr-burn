"""Tests for herdr-plugin.toml — the file that decides whether anyone can
install this plugin at all.

Two real bugs shipped here undetected and both were invisible to every other
test, because nothing in the repo ever parsed the manifest: a prerelease
``min_herdr_version`` that herdr rejects outright, and a bare ``python`` command
that does not exist on macOS or most Linux. These assertions encode the two
constraints the installed binary enforces (verified against
0.8.0-preview.2026-08-04) so a regression fails here rather than at a stranger's
install.

Requires tomllib (3.11+); skipped on older interpreters, where the flat-config
fallback parser in ``config.py`` cannot read a manifest's arrays of tables.
"""
from __future__ import annotations

import os
import unittest

try:
    import tomllib
except ImportError:  # pragma: no cover - 3.8-3.10
    tomllib = None

_HERE = os.path.dirname(os.path.abspath(__file__))
_MANIFEST = os.path.join(_HERE, os.pardir, "herdr-plugin.toml")

# The interpreter each platform actually ships. macOS 12.3+ and most Linux have
# python3 and no python; the Windows python.org installer is the reverse.
_INTERPRETER = {"linux": "python3", "macos": "python3", "windows": "python"}


@unittest.skipIf(tomllib is None, "requires tomllib (Python 3.11+)")
class ManifestTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(_MANIFEST, "rb") as fh:
            cls.manifest = tomllib.load(fh)

    def entrypoints(self):
        """Every action and pane, as (kind, entry) pairs."""
        for kind in ("actions", "panes"):
            for entry in self.manifest.get(kind, []):
                yield kind, entry

    def test_min_herdr_version_is_plain_semver(self):
        # herdr answers a prerelease string with invalid_plugin_min_herdr_version
        # ("must be a semantic version like 0.8.0") and refuses to load at all.
        version = self.manifest["min_herdr_version"]
        self.assertNotIn("-", version, "prerelease min_herdr_version is rejected by herdr")
        parts = version.split(".")
        self.assertEqual(len(parts), 3, "expected MAJOR.MINOR.PATCH")
        for part in parts:
            self.assertTrue(part.isdigit(), "non-numeric version component: " + part)

    def test_entrypoint_ids_are_unique(self):
        # duplicate_plugin_action_id / duplicate_plugin_pane_id are hard errors,
        # even when the two entries declare disjoint platforms.
        for kind in ("actions", "panes"):
            ids = [entry["id"] for entry in self.manifest.get(kind, [])]
            self.assertEqual(sorted(ids), sorted(set(ids)), "duplicate id in " + kind)

    def test_every_declared_platform_has_a_working_entrypoint(self):
        """No platform in `platforms` may be left without a usable command."""
        declared = set(self.manifest["platforms"])
        self.assertTrue(declared, "top-level platforms must not be empty")

        for kind, entry in self.entrypoints():
            # An entry with no platforms key inherits the top-level list.
            for platform in entry.get("platforms", sorted(declared)):
                self.assertIn(platform, declared, entry["id"] + " targets an undeclared platform")

        # Group the -windows variants back with their base id, then assert each
        # logical entrypoint is reachable from every platform we claim to support.
        for kind in ("actions", "panes"):
            covered = {}
            for entry in self.manifest.get(kind, []):
                base = entry["id"][: -len("-windows")] if entry["id"].endswith("-windows") else entry["id"]
                covered.setdefault(base, set()).update(entry.get("platforms", sorted(declared)))
            for base, platforms in covered.items():
                self.assertEqual(
                    platforms,
                    declared,
                    "{} '{}' is unreachable on {}".format(kind[:-1], base, sorted(declared - platforms)),
                )

    def test_commands_use_the_interpreter_that_exists_on_their_platform(self):
        for kind, entry in self.entrypoints():
            platforms = entry.get("platforms", sorted(self.manifest["platforms"]))
            command = entry["command"]
            self.assertTrue(command, entry["id"] + " has an empty command")
            expected = {_INTERPRETER[platform] for platform in platforms}
            self.assertEqual(
                len(expected),
                1,
                "{} spans platforms with different interpreters: {}".format(entry["id"], sorted(platforms)),
            )
            self.assertEqual(
                command[0],
                expected.pop(),
                "{} runs '{}', which is absent on {}".format(entry["id"], command[0], sorted(platforms)),
            )

    def test_pane_sizes_only_on_popups(self):
        # invalid_plugin_pane_size: width/height are popup-only.
        for entry in self.manifest.get("panes", []):
            if entry.get("placement") != "popup":
                self.assertNotIn("width", entry, entry["id"] + " sets width on a non-popup")
                self.assertNotIn("height", entry, entry["id"] + " sets height on a non-popup")
