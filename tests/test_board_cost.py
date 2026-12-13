# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 ChronoRixun
"""What keeps `board` cheap (direct process reads, caches shared between calls), command-line `watch` entries,
the per-job --mcp opt-in, Codex jobs held back by a quiet window, and questions read from Kimi tool calls."""
import contextlib
import io
import json
import os
import sys
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import claude_agents as CA
import delegate as D
import feed as F
import procinfo
from tests.helpers import temporary_directory
from tests.test_phase import make_job
from tests.test_quiet import RESOURCES


def no_sleep(_seconds):
    raise AssertionError("slept")


class ProcessReaderTests(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "reads Windows processes")
    def test_lists_this_process_with_its_path_and_command_line(self):
        rows = procinfo.list_processes({"python"})
        mine = next(r for r in rows if r[0] == str(os.getpid()))
        self.assertEqual(Path(mine[2]).resolve(), Path(sys.executable).resolve())
        self.assertTrue(mine[3])                              # asked for python's command lines
        self.assertTrue(all(r[3] is None for r in rows if not r[1].casefold().startswith("python")))
        self.assertTrue(all(len(r) == 3 for r in procinfo.list_processes()))
        used = procinfo.cpu_seconds([os.getpid(), 999999999])
        self.assertIn(str(os.getpid()), used)
        self.assertNotIn("999999999", used)

    @unittest.skipIf(os.name == "nt", "the fallback is for other systems")
    def test_other_systems_fall_back(self):
        self.assertIsNone(procinfo.list_processes())
        self.assertIsNone(procinfo.cpu_seconds([os.getpid()]))

    def test_feed_uses_the_direct_reader_when_it_answers(self):
        with patch.object(procinfo, "list_processes", return_value=[["1", "a.exe", "C:/a.exe"]]), \
                patch.object(F.subprocess, "run", side_effect=AssertionError("started a process")):
            self.assertEqual(F.read_processes(), [["1", "a.exe", "C:/a.exe"]])


class WatchCommandLineTests(unittest.TestCase):
    def test_entries_and_arguments(self):
        self.assertEqual(D.watch_entry("python server.py"), ("python", None, "server.py"))
        self.assertEqual(D.watch_entry("runtime/App.exe"), ("app", "runtime", None))
        entry = D.watch_entry("python server.py")
        self.assertTrue(D.watch_matches(entry, "python.exe", "", r'python C:\x\server.py --port 1'))
        self.assertTrue(D.watch_matches(entry, "Python.exe", "", 'python "D:/x y/Server.py"'))
        self.assertTrue(D.watch_matches(entry, "python.exe", "", "python server.py"))
        self.assertFalse(D.watch_matches(entry, "python.exe", "", r"python C:\x\oldserver.py"))
        self.assertFalse(D.watch_matches(entry, "python.exe", "", "python server.pyc"))
        self.assertFalse(D.watch_matches(entry, "python.exe", "", None))        # unreadable command line
        self.assertFalse(D.watch_matches(entry, "pythonw.exe", "", "pythonw server.py"))

    def test_unleased_warning_names_the_command_line_entry(self):
        with temporary_directory() as td:
            watched = dict(RESOURCES, game=dict(RESOURCES["game"], watch=["python server.py", "probe-tool"]))
            procs = [["1", "python.exe", "C:/py/python.exe", "python D:/srv/server.py"],
                     ["2", "python.exe", "C:/py/python.exe", "python D:/srv/oldserver.py"],
                     ["3", "probe-tool.exe", "C:/t/probe-tool.exe", None]]
            seen = {}

            def read(command_lines=False):
                seen["asked"] = command_lines
                return procs

            with patch.multiple(D, DELEGATE_ROOT=Path(td), JOBS_ROOT=Path(td) / "jobs"), \
                    patch.dict(D.CONFIG, resources=watched, compiler_processes=[]), \
                    patch.object(F, "read_processes", read):
                self.assertEqual(D.unleased_warning(),
                                 "  WARN: programs running while nobody holds game: probe-tool x1, python server.py x1")
            self.assertEqual(seen["asked"], {"python"})          # only python's command lines are read


class SharedCacheTests(unittest.TestCase):
    def setUp(self):
        self._td = temporary_directory()
        self.td = Path(self._td.__enter__())
        self.addCleanup(self._td.__exit__, None, None, None)
        p = patch.multiple(D, DELEGATE_ROOT=self.td, JOBS_ROOT=self.td / "jobs")
        p.start()
        self.addCleanup(p.stop)

    def test_a_recent_cpu_sample_replaces_the_wait(self):
        (self.td / D.CPU_SAMPLES_CACHE).write_text(json.dumps(
            {"10": [time.time() - 30, 5.0], "11": [time.time() - 30, 7.0]}), encoding="utf-8")
        with patch.object(D, "cpu_seconds", lambda pids: {"10": 5.0, "11": 9.0}), \
                patch.object(D.time, "sleep", no_sleep):
            self.assertEqual(D.busy_only(["10", "11"]), ["11"])
        # an older sample, or none, still means a short wait
        samples = iter([{"12": 1.0}, {"12": 1.5}])
        slept = []
        with patch.object(D, "cpu_seconds", lambda pids: next(samples)), \
                patch.object(D.time, "sleep", slept.append):
            self.assertEqual(D.busy_only(["12"], wait=0), ["12"])
        self.assertEqual(slept, [0])
        saved = json.loads((self.td / D.CPU_SAMPLES_CACHE).read_text(encoding="utf-8"))
        self.assertEqual(saved["12"][1], 1.5)

    def test_finished_jobs_sessions_are_remembered(self):
        done, _ = make_job(self.td, "job-done", state="done", session_id="ABC")
        live, _ = make_job(self.td, "job-live", session_id="def")
        make_job(self.td, "job-kimi", state="done", backend="kimi", session_id="ghi")
        first = D.codex_relay_sessions()
        self.assertEqual(sorted(first), ["abc", "def"])
        cache = json.loads((self.td / D.CODEX_SESSIONS_CACHE).read_text(encoding="utf-8"))
        self.assertEqual(sorted(cache), ["job-done", "job-kimi"])       # a running job may still change
        (done / "status.json").unlink()                                 # not read again
        self.assertEqual(D.codex_relay_sessions(), first)

    def test_a_runner_that_died_long_ago_costs_no_wait(self):
        jd, _ = make_job(self.td, "job-gone", runner_pid=999999999)
        old = time.time() - 600
        os.utime(jd / "status.json", (old, old))
        with patch.object(D, "runner_alive", lambda st: False), patch.object(D.time, "sleep", no_sleep):
            self.assertEqual(D.effective_status(jd)["state"], "lost")

    def test_parent_notices_carry_on_from_a_saved_place(self):
        parent = self.td / "session.jsonl"
        killed = '{"timestamp": "2026-12-13T10:00:00Z", "x": "<task-notification><task-id>a1</task-id><status>killed</status>"}\n'
        parent.write_text('{"other": 1}\n' + killed, encoding="utf-8")
        notes = CA.ParentNotices(parent)
        notes.pump()
        again = CA.ParentNotices(parent)
        again.restore(json.loads(json.dumps(notes.state())))
        self.assertEqual(again.offset, parent.stat().st_size)
        self.assertEqual(again.killed, notes.killed)
        again.restore("rubbish")                     # a bad cache entry is ignored
        self.assertEqual(again.offset, parent.stat().st_size)


class CodexRunOptionTests(unittest.TestCase):
    def setUp(self):
        self._td = temporary_directory()
        self.td = Path(self._td.__enter__())
        self.addCleanup(self._td.__exit__, None, None, None)
        (self.td / "brief.md").write_text("Do the task.", encoding="utf-8")
        self.started = []
        for p in (patch.multiple(D, DELEGATE_ROOT=self.td, JOBS_ROOT=self.td / "jobs", AGENTS_ROOT=self.td / "agents",
                                 spawn_runner=lambda jd, meta: self.started.append(jd.name),
                                 wait_for=lambda jd, wait: None, quiet_rows=lambda now=None: self.quiet),
                  patch.dict(D.CONFIG, codex_mcp_allow=[], codex_mcp_on_request=["rea"])):
            p.start()
            self.addCleanup(p.stop)
        self.quiet = []

    def run_job(self, profile="gpt-luna-med", **kw):
        base = dict(profile=profile, prompt_file=str(self.td / "brief.md"), cwd=str(self.td), name=None,
                    mode="write", preamble=[], effort=None, add_dir=[], agy_mode=None, resume=None, after=None,
                    after_ok=False, wait=0, max_minutes=5, approved=None, max_usd=None, mcp=None,
                    ignore_quiet=False)
        base.update(kw)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            D.cmd_run(SimpleNamespace(**base))
        return out.getvalue()

    def refused(self, **kw):
        with self.assertRaises(SystemExit) as caught:
            self.run_job(**kw)
        return str(caught.exception.code)

    def newest_meta(self):
        return json.loads(sorted((self.td / "jobs").iterdir())[-1].joinpath("meta.json").read_text(encoding="utf-8"))

    def test_mcp_servers_only_on_request(self):
        self.assertIn("codex_mcp_on_request (rea)", self.refused(mcp=["desk"]))
        self.assertIn("only to Codex profiles", self.refused(profile="kimi-k3", mcp=["rea"]))
        self.assertIn("mcp=rea", self.run_job(mcp=["rea"]))
        meta = self.newest_meta()
        self.assertEqual(meta["mcp"], ["rea"])
        toml = self.td / "config.toml"
        toml.write_text("[mcp_servers.rea]\ncommand='x'\n[mcp_servers.desk]\ncommand='y'\n", encoding="utf-8")
        self.assertEqual(D.codex_tool_overrides(toml, mcp=meta["mcp"])[1::2],
                         ["features.apps=false", "mcp_servers.desk.enabled=false"])
        self.assertIn("mcp_servers.rea.enabled=false", D.codex_tool_overrides(toml))
        time.sleep(1.1)                                     # job ids carry the second they were made
        self.assertNotIn("mcp", self.run_job())
        self.assertNotIn("mcp", self.newest_meta())

    def test_a_follow_up_keeps_its_sessions_servers(self):
        self.run_job(mcp=["rea"])
        first = sorted((self.td / "jobs").iterdir())[-1]
        st = json.loads((first / "status.json").read_text(encoding="utf-8")) if (first / "status.json").exists() else {}
        st.update(state="done", session_id="s-1", finished=time.time())
        (first / "status.json").write_text(json.dumps(st), encoding="utf-8")
        time.sleep(1.1)                                     # job ids carry the second they were made
        self.run_job(resume=first.name)
        self.assertEqual(self.newest_meta()["mcp"], ["rea"])

    def test_a_held_quiet_window_holds_new_codex_jobs_back(self):
        self.quiet = [dict(holder="timing", granted=True, kinds=["build"], until=time.time() + 600)]
        out = self.run_job()
        self.assertIn("starts when the quiet window held by timing ends", out)
        self.assertEqual(self.started, [])
        queued = sorted((self.td / "jobs").iterdir())[-1]
        board = io.StringIO()
        with contextlib.redirect_stdout(board), patch.object(D, "_native_records", lambda: []), \
                patch.dict(D.CONFIG, resources={}):
            D.cmd_board(SimpleNamespace(hours=1))
        self.assertIn("behind the quiet window of timing", board.getvalue())
        self.quiet = []
        self.assertEqual(D.start_ready(), [queued.name])
        # --ignore-quiet, the window's own job, and other backends start at once
        self.quiet = [dict(holder="job-t", granted=True, kinds=["build"], until=time.time() + 600)]
        time.sleep(1.1)
        self.assertIn("STARTED", self.run_job(ignore_quiet=True))
        time.sleep(1.1)
        with patch.dict(os.environ, DELEGATE_JOB="job-t"):
            self.assertIn("STARTED", self.run_job())
        self.assertIn("STARTED", self.run_job(profile="nous-deepseek-flash"))
        # a quiet window that is only queued holds nothing back
        self.quiet = [dict(holder="later", granted=False, kinds=["build"], since=time.time(), minutes=30,
                           waiting_on={})]
        time.sleep(1.1)
        self.assertIn("STARTED", self.run_job())


class KimiQuestionTests(unittest.TestCase):
    def test_the_question_is_read_from_the_calls_own_command(self):
        with temporary_directory() as td, patch.multiple(D, JOBS_ROOT=Path(td) / "jobs", DELEGATE_ROOT=Path(td)), \
                patch.object(D.notify, "question", lambda *a, **k: None):
            jd, meta = make_job(td, "job-k", backend="kimi")
            command = 'python "D:/x/delegate.py" ask --job job-k "dummy"; echo exit=$?'
            call = dict(role="assistant", tool_calls=[
                dict(type="function", function=dict(name="Bash", arguments=json.dumps(dict(command="git status")))),
                dict(type="function", function=dict(name="Bash", arguments=json.dumps(dict(command=command, timeout=30))))])
            (jd / "events.jsonl").write_text(json.dumps(call) + "\n", encoding="utf-8")
            D.ActivityTail(meta, jd).pump()
            self.assertEqual(D.open_question(jd)["text"], "dummy")
        self.assertEqual(D.tool_call_command(dict(function=dict(arguments="not json"))), "not json")
        self.assertEqual(D.tool_call_command(dict(function=dict(arguments='{"path": "a"}'))), '{"path": "a"}')


if __name__ == "__main__":
    unittest.main()
