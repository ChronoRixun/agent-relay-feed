# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 ChronoRixun
"""Which Codex CLI the bridge runs. No Codex is started: the copies and their versions are synthetic."""
import os
import unittest
from unittest.mock import patch

import delegate as D
from tests.helpers import temporary_directory


class FindCodexTests(unittest.TestCase):
    def setUp(self):
        self._td = temporary_directory()
        self.td = self._td.__enter__()
        self.addCleanup(self._td.__exit__, None, None, None)
        self.addCleanup(D._codex_found.clear)
        D._codex_found.clear()

    def copy(self, *parts):
        path = os.path.join(self.td, *parts)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "w").close()
        return path

    def test_the_newest_copy_wins_over_the_newest_file(self):
        old = self.copy("OpenAI", "Codex", "bin", "a1", "codex.exe")       # left behind by an older app
        store = self.copy("WindowsApps", "OpenAI.Codex_1", "app", "resources", "codex.exe")
        versions = {old: (0, 167, 0), store: (0, 177, 1)}
        os.utime(old, (2_000_000_000, 2_000_000_000))                      # newer file, older program
        env = {k: v for k, v in os.environ.items() if k != "DELEGATE_CODEX"}
        with patch.dict(os.environ, dict(env, LOCALAPPDATA=self.td), clear=True), \
                patch.object(D, "_store_codex", return_value=store), patch.object(D.shutil, "which", return_value=None), \
                patch.object(D, "codex_version", side_effect=lambda exe: versions[exe]):
            self.assertEqual(D.find_codex(), store)
            # asked again in the same process, it does not look again
            with patch.object(D, "_store_codex", side_effect=AssertionError("looked again")):
                self.assertEqual(D.find_codex(), store)

    def test_the_owner_can_name_one(self):
        chosen = self.copy("tools", "codex.exe")
        with patch.dict(os.environ, {"DELEGATE_CODEX": chosen}):
            self.assertEqual(D.find_codex(), chosen)

    def test_unreadable_versions_fall_back_to_the_newest_file(self):
        a = self.copy("OpenAI", "Codex", "bin", "a1", "codex.exe")
        b = self.copy("OpenAI", "Codex", "bin", "b2", "codex.exe")
        os.utime(a, (1_000_000_000, 1_000_000_000))
        env = {k: v for k, v in os.environ.items() if k != "DELEGATE_CODEX"}
        with patch.dict(os.environ, dict(env, LOCALAPPDATA=self.td), clear=True), \
                patch.object(D, "_store_codex", return_value=None), patch.object(D.shutil, "which", return_value=None), \
                patch.object(D, "codex_version", return_value=()):
            self.assertEqual(D.find_codex(), b)

    def test_none_found(self):
        env = {k: v for k, v in os.environ.items() if k != "DELEGATE_CODEX"}
        with patch.dict(os.environ, dict(env, LOCALAPPDATA=self.td), clear=True), \
                patch.object(D, "_store_codex", return_value=None), patch.object(D.shutil, "which", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "DELEGATE_CODEX"):
                D.find_codex()

    def test_version_text(self):
        class Done:
            stdout = "codex-cli 0.167.0-alpha.3.2\n"
        with patch.object(D.subprocess, "run", return_value=Done()):
            self.assertEqual(D.codex_version("codex"), (0, 167, 0))
        with patch.object(D.subprocess, "run", side_effect=OSError):
            self.assertEqual(D.codex_version("codex"), ())


if __name__ == "__main__":
    unittest.main()
