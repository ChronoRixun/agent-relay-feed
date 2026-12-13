# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 ChronoRixun
"""The pre-run guard of Nous jobs: tool calls that would write outside the job are refused before they run."""
import io
import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

import delegate as D
import nous
import preguard
from tests.helpers import temporary_directory


class PreRunGuardTests(unittest.TestCase):
    def setUp(self):
        self._td = temporary_directory()
        self.td = Path(self._td.__enter__())
        self.addCleanup(self._td.__exit__, None, None, None)
        self.home = self.td / "home"
        self.work = self.td / "work"
        self.extra = self.td / "extra"
        self.jd = self.td / "jobs" / "job-n"
        for d in (self.home / ".claude", self.work, self.extra, self.jd):
            d.mkdir(parents=True)
        self.policy(mode="write")

    def policy(self, **kw):
        base = dict(cwd=str(self.work), allowed=[str(self.extra), str(self.jd)], keep=[str(self.extra)],
                    home=str(self.home), mode="write")
        base.update(kw)
        (self.jd / preguard.POLICY).write_text(json.dumps(base), encoding="utf-8")

    def call(self, tool, **tool_input):
        err = io.StringIO()
        with patch("sys.stderr", err):
            code = preguard.main([str(self.jd)], io.StringIO(json.dumps(dict(tool_name=tool, tool_input=tool_input))))
        return code, err.getvalue()

    def p(self, path):
        return str(path).replace("\\", "/")

    def test_writes_inside_the_job_run(self):
        self.assertEqual(self.call("WriteFile", path=self.p(self.work / "a.txt"), content="x")[0], 0)
        self.assertEqual(self.call("WriteFile", path="relative/b.txt", content="x")[0], 0)
        self.assertEqual(self.call("Bash", command=f'echo hi > "{self.p(self.extra / "out.txt")}"')[0], 0)
        self.assertEqual(self.call("Bash", command=f'rm -rf "{self.p(self.jd / "tmp" / "cache")}"')[0], 0)
        self.assertEqual(self.call("ReadFile", path=self.p(self.home / "elsewhere.txt"))[0], 0)
        self.assertFalse((self.jd / preguard.BLOCKED_LOG).exists())

    def test_writes_outside_are_refused_with_a_reason(self):
        code, why = self.call("WriteFile", path=self.p(self.td / "other" / "x.txt"), content="x")
        self.assertEqual(code, 2)
        self.assertIn("BLOCKED by the relay bridge", why)
        self.assertIn("outside the job's working folder", why)
        code, why = self.call("Bash", command=f'cat >> "{self.p(self.home / ".claude" / "sessions")}/../../"')
        self.assertEqual(code, 2)                        # resolves to the home folder itself
        code, why = self.call("Bash", command=f'touch "{self.p(self.home / ".claude" / "stray.txt")}"')
        self.assertEqual(code, 2)
        self.assertIn("under ~/.claude or ~/.kimi*", why)
        blocked = (self.jd / preguard.BLOCKED_LOG).read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(blocked), 3)

    def test_deleting_its_own_folder_is_refused(self):
        code, why = self.call("Bash", command=f'cd "{self.p(self.work)}" && rm -rf "{self.p(self.work)}"')
        self.assertEqual(code, 2)
        self.assertIn("the job's own working folder", why)

    def test_read_mode_keeps_file_tools_out_of_the_working_folder(self):
        self.policy(mode="read")
        self.assertEqual(self.call("WriteFile", path=self.p(self.work / "a.txt"), content="x")[0], 2)
        self.assertEqual(self.call("WriteFile", path=self.p(self.jd / "notes.md"), content="x")[0], 0)

    def test_anything_unexpected_lets_the_call_run(self):
        self.assertEqual(preguard.main([str(self.td / "no-such-job")], io.StringIO("{}")), 0)
        self.assertEqual(preguard.main([str(self.jd)], io.StringIO("not json")), 0)
        self.assertEqual(preguard.main([], io.StringIO("{}")), 0)

    def test_the_runner_writes_the_rules_and_the_hook(self):
        meta = dict(cwd=str(self.work), add_dirs=[str(self.extra)], mode="write", profile="nous-x", backend="kimi",
                    kimi_home=str(self.jd / "kimi-home"))
        with patch.multiple(D, JOBS_ROOT=self.td / "jobs", AGENTS_ROOT=self.td / "agents", HOME=self.home):
            command = D.pre_run_guard(self.jd, meta)
            self.assertIn("preguard.py", command)
            rules = json.loads((self.jd / preguard.POLICY).read_text(encoding="utf-8"))
            self.assertEqual(rules["cwd"], str(self.work))
            self.assertIn(str(self.extra), rules["allowed"])
            with patch.dict(D.CONFIG, guard_block=False):
                self.assertIsNone(D.pre_run_guard(self.jd, meta))
        home = nous.prepare_home(self.jd / "kimi-home", command)
        text = (home / "config.toml").read_text(encoding="utf-8")
        self.assertIn('[[hooks]]\nevent = "PreToolUse"', text)
        import tomllib
        self.assertEqual(tomllib.loads(text)["hooks"][0]["command"], command)
        self.assertNotIn("hooks", tomllib.loads(nous.config_toml()))

    def test_a_refused_call_is_reported_as_refused_not_as_a_write(self):
        outside = self.p(self.td / "other" / "x.txt")
        err = io.StringIO()
        with patch("sys.stderr", err):
            preguard.main([str(self.jd)], io.StringIO(json.dumps(dict(
                tool_name="Bash", tool_call_id="call_1", tool_input=dict(command=f'echo x > "{outside}"')))))
        events = [json.dumps(dict(role="assistant", tool_calls=[
            dict(id="call_1", function=dict(name="Bash", arguments=json.dumps(dict(command=f'echo x > "{outside}"')))),
            dict(id="call_2", function=dict(name="Bash", arguments=json.dumps(dict(command="git status"))))]))]
        kept, found = D.drop_refused_calls(self.jd, events)
        self.assertEqual([c["id"] for c in json.loads(kept[0])["tool_calls"]], ["call_2"])
        self.assertIn("GUARD: refused 1 tool call before it ran (nothing was changed by it)", found[0]["text"])
        self.assertEqual(D.drop_refused_calls(self.td, events), (events, []))


if __name__ == "__main__":
    unittest.main()
