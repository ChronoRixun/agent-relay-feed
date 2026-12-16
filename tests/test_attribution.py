# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 ChronoRixun
"""Worker commits must credit nobody but the owner: no Co-Authored-By or Generated-with lines."""
import os
import stat
import subprocess
import time
import unittest
from pathlib import Path

import delegate as D
import results as R
from tests.helpers import temporary_directory


def git(repo, *args):
    env = dict(os.environ, GIT_AUTHOR_NAME="Owner", GIT_AUTHOR_EMAIL="owner@example.invalid",
               GIT_COMMITTER_NAME="Owner", GIT_COMMITTER_EMAIL="owner@example.invalid")
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True, env=env).stdout.strip()


class AttributionTests(unittest.TestCase):
    def setUp(self):
        self._td = temporary_directory()
        self.repo = Path(self._td.__enter__())
        self.addCleanup(self._td.__exit__, None, None, None)
        self.addCleanup(self.writable)          # runs first: git leaves its object files read-only
        git(self.repo, "init", "-q")
        git(self.repo, "config", "commit.gpgsign", "false")

    def writable(self):
        for root, _dirs, files in os.walk(self.repo):
            for name in files:
                os.chmod(os.path.join(root, name), stat.S_IWRITE | stat.S_IREAD)

    def commit(self, message):
        (self.repo / "f.txt").write_text(message, encoding="utf-8")
        git(self.repo, "add", "f.txt")
        git(self.repo, "commit", "-q", "-m", message)
        return git(self.repo, "rev-parse", "HEAD")

    def test_attribution_lines_are_found(self):
        clean = self.commit("Fix the loader\n\nExplains the change.")
        self.assertEqual(R.attributed_commits(str(self.repo), clean), [])
        started = time.time()
        credited = self.commit("Fix the parser\n\nCo-Authored-By: Some Model <bot@example.invalid>")
        tool = self.commit("Tidy up\n\n\U0001F916 Generated with Some Tool")
        found = R.attributed_commits(str(self.repo), tool, started)
        self.assertEqual({sha for sha, _ in found}, {credited, tool})
        self.assertEqual(R.attributed_commits(str(self.repo), clean, started), [])

    def test_claim_check_flags_a_credited_commit(self):
        head = self.commit("Change\n\nco-authored-by: Helper <h@example.invalid>")
        findings = R.verify({"verdict": "pass", "summary": "x",
                             "commits": [{"repo": str(self.repo), "head": head}]})
        flagged = [f["text"] for f in findings if not f["ok"]]
        self.assertTrue(any("credit someone besides the owner" in t for t in flagged), flagged)

    def test_every_worker_is_told(self):
        self.assertIn("no Co-Authored-By", D.COMMON_RULES)


if __name__ == "__main__":
    unittest.main()
