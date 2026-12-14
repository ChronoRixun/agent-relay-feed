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


class OwnerTests(unittest.TestCase):
    """Two supervisors on one board: each wait --any reports only its own jobs."""

    def setUp(self):
        self._td = temporary_directory()
        self.td = Path(self._td.__enter__())
        self.addCleanup(self._td.__exit__, None, None, None)
        import native_agents
        for p in (patch.multiple(D, JOBS_ROOT=self.td / "jobs", DELEGATE_ROOT=self.td, AGENTS_ROOT=self.td / "agents",
                                 runner_alive=lambda st: True, WAIT_ANY_POLL_S=0.05),
                  patch.object(native_agents, "NativeAgents", lambda **kw: SimpleNamespace(scan=lambda: []))):
            p.start()
            self.addCleanup(p.stop)

    def job(self, name, owner=None, **status):
        jd, meta = make_job(self.td, name, **status)
        if owner:
            meta["owner"] = owner
        (jd / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
        (jd / "journal.jsonl").write_text("", encoding="utf-8")
        return jd

    def wait(self, owner=None):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            D.wait_any(0.2, owner=owner)
        return out.getvalue()

    def test_each_supervisor_gets_only_its_own_news(self):
        self.job("job-alpha", owner="team-a", state="done")
        self.job("job-b", owner="team-b", state="done")
        self.job("job-plain", state="done")
        asking = self.job("job-ask", owner="team-b")
        D.journal(asking, "asked", "Ship it?")
        b_news = self.wait("team-b")
        self.assertIn("OUTCOME: job-b done", b_news)
        self.assertIn("QUESTION: job-ask", b_news)
        self.assertNotIn("job-alpha", b_news)
        self.assertNotIn("job-plain", b_news)
        self.assertIn("wait --any --owner team-b", b_news)
        plain = self.wait()
        self.assertIn("OUTCOME: job-plain done", plain)
        self.assertNotIn("job-alpha", plain)
        self.assertNotIn("job-ask", plain)
        self.assertIn("OUTCOME: job-alpha done", self.wait("team-a"))
        self.assertNotIn("OUTCOME", self.wait("team-a"))           # once each

    def test_run_records_the_owner_and_follow_ups_keep_it(self):
        (self.td / "brief.md").write_text("Do it.", encoding="utf-8")
        args = dict(profile="nous-deepseek-flash", prompt_file=str(self.td / "brief.md"), cwd=str(self.td), name=None,
                    mode="write", preamble=[], effort=None, add_dir=[], agy_mode=None, resume=None, after=None,
                    after_ok=False, wait=0, max_minutes=5, approved=None, max_usd=None, mcp=None,
                    ignore_quiet=False, owner="team-b")
        with patch.multiple(D, spawn_runner=lambda jd, meta: None, wait_for=lambda jd, wait: None), \
                patch.object(D.nous, "read_key", lambda cfg: "k"), contextlib.redirect_stdout(io.StringIO()):
            D.cmd_run(SimpleNamespace(**args))
            first = sorted((self.td / "jobs").iterdir())[-1]
            self.assertEqual(json.loads((first / "meta.json").read_text(encoding="utf-8"))["owner"], "team-b")
            (first / "status.json").write_text(json.dumps(dict(state="done", session_id="s", finished=1)),
                                               encoding="utf-8")
            time.sleep(1.1)
            D.cmd_run(SimpleNamespace(**dict(args, owner=None, resume=first.name)))
            second = sorted((self.td / "jobs").iterdir())[-1]
            self.assertEqual(json.loads((second / "meta.json").read_text(encoding="utf-8"))["owner"], "team-b")
            with self.assertRaises(SystemExit):
                D.cmd_run(SimpleNamespace(**dict(args, owner="two words")))


class PartialHoldTests(unittest.TestCase):
    def test_a_session_holding_part_of_a_quiet_resource_is_told(self):
        resources = dict(build=dict(slots=2, quiet=True), desktop=dict(slots=1), game=dict(slots=4, quiet=True))
        with patch.dict(D.CONFIG, resources=resources):
            self.assertIn("you hold 1 of 2 build slots", D.partial_hold_note("build", 1, is_job=False))
            self.assertIsNone(D.partial_hold_note("build", 2, is_job=False))
            self.assertIsNone(D.partial_hold_note("build", 1, is_job=True))      # workers lease to use the slot
            self.assertIsNone(D.partial_hold_note("desktop", 1, is_job=False))


class QuietHolderScriptTests(unittest.TestCase):
    """A script run inside a quiet window: told whose window it is, and its release keeps the window whole."""

    def test_a_script_inside_the_window(self):
        with temporary_directory() as td, patch.multiple(D, DELEGATE_ROOT=Path(td), JOBS_ROOT=Path(td) / "jobs",
                                                         owner_programs=lambda names: []), \
                patch.dict(D.CONFIG, resources=dict(game=dict(slots=2, quiet=True), build=dict(slots=2, quiet=True))):
            def lease(holder, resource, **kw):
                args = dict(job=None, holder=holder, wait=0, count=1, max_minutes=None, kinds=None, resource=resource)
                args.update(kw)
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    D.cmd_lease(SimpleNamespace(**args))
                return out.getvalue().splitlines()
            self.assertTrue(lease("chain", "quiet", max_minutes=30)[-1].startswith("GRANTED"))
            other = lease("chain-ab", "game")
            self.assertIn("--as chain", other[0])
            self.assertTrue(other[-1].startswith("NOT YET"))             # the last line stays the answer
            self.assertTrue(lease("chain", "game")[-1].startswith("GRANTED"))
            with contextlib.redirect_stdout(io.StringIO()):
                D.cmd_release(SimpleNamespace(job=None, holder="chain", resource="game"))
            held = D.leases.holding(D.DELEGATE_ROOT, "game", "chain")
            self.assertEqual(len(held), 2)                               # the window's slots stay with it
            # a session's partial hold: the note comes before GRANTED
            with contextlib.redirect_stdout(io.StringIO()):
                D.cmd_release(SimpleNamespace(job=None, holder="chain", resource="quiet"))
            lines = lease("measure", "build")
            self.assertTrue(lines[0].startswith("NOTE: you hold 1 of 2 build slots"))
            self.assertTrue(lines[-1].startswith("GRANTED"))


class SlotsForScriptsTests(unittest.TestCase):
    def setUp(self):
        self._td = temporary_directory()
        self.td = Path(self._td.__enter__())
        self.addCleanup(self._td.__exit__, None, None, None)
        for p in (patch.multiple(D, DELEGATE_ROOT=self.td, JOBS_ROOT=self.td / "jobs", AGENTS_ROOT=self.td / "agents",
                                 owner_programs=lambda names: [], ASK_POLL_S=0.05),
                  patch.dict(D.CONFIG, resources=dict(build=dict(slots=1, quiet=True), desktop=dict(slots=1)),
                             compiler_processes=[], lease_long_wait_minutes=20)):
            p.start()
            self.addCleanup(p.stop)

    def lease(self, holder, resource, job=None, **kw):
        args = dict(job=job, holder=None if job else holder, wait=0, count=1, max_minutes=None, kinds=None,
                    resource=resource)
        args.update(kw)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            D.cmd_lease(SimpleNamespace(**args))
        return out.getvalue()

    def test_json_keeps_holders_and_waiters_apart(self):
        self.lease("first", "build")
        self.lease("second", "build")                       # refused: now waiting
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            D.cmd_slots(SimpleNamespace(json=True))
        data = json.loads(out.getvalue())
        build = next(r for r in data["resources"] if r["name"] == "build")
        self.assertEqual([h["holder"] for h in build["held"]], ["first"])
        self.assertEqual([w["holder"] for w in build["waiting"]], ["second"])
        self.assertEqual(build["free"], 0)
        self.assertEqual(data["quiet"], [])

    def test_a_worker_behind_a_long_quiet_window_is_told_to_stop_asking(self):
        make_job(self.td, "job-w")
        self.lease("timing", "quiet", max_minutes=90)
        started = time.time()
        reply = self.lease(None, "build", job="job-w", wait=30)
        self.assertLess(time.time() - started, 5)               # answered at once, not after the wait
        self.assertIn("too long to wait", reply)
        self.assertIn("NOT RUN", reply)
        # a short window, or a named holder such as a script, waits as before
        self.assertNotIn("too long", self.lease("script", "build", wait=0.2))
        with contextlib.redirect_stdout(io.StringIO()):
            D.cmd_release(SimpleNamespace(job=None, holder="timing", resource="quiet"))
        self.lease("timing", "quiet", max_minutes=10)
        self.assertNotIn("too long", self.lease(None, "build", job="job-w", wait=0.2))
        self.assertEqual(D.quiet_minutes_left("a quiet window is held by t for 42 more minutes"), 42)
        self.assertIsNone(D.quiet_minutes_left("every slot is taken"))


class CleanTempTests(unittest.TestCase):
    def test_a_finished_jobs_temp_goes_and_what_a_link_points_to_stays(self):
        with temporary_directory() as td, patch.multiple(D, JOBS_ROOT=Path(td) / "jobs", DELEGATE_ROOT=Path(td)):
            jd, _ = make_job(td, "job-t", state="done")
            (jd / "tmp" / "deep").mkdir(parents=True)
            (jd / "tmp" / "deep" / "big.bin").write_bytes(b"x" * 4096)
            keep = Path(td) / "precious"
            keep.mkdir()
            (keep / "file.txt").write_text("keep me", encoding="utf-8")
            if os.name == "nt":
                import _winapi
                _winapi.CreateJunction(str(keep), str(jd / "tmp" / "link"))
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                D.cmd_clean_tmp(SimpleNamespace(job="job-t", finished=False))
            self.assertIn("CLEANED job-t: 1 file", out.getvalue())
            self.assertFalse((jd / "tmp").exists())
            self.assertEqual((keep / "file.txt").read_text(encoding="utf-8"), "keep me")
            running, _ = make_job(td, "job-r")
            (running / "tmp").mkdir()
            (running / "tmp" / "x").write_text("x", encoding="utf-8")
            with patch.object(D, "runner_alive", lambda st: True):
                with self.assertRaises(ValueError):
                    D.clean_temp(running)
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    D.cmd_clean_tmp(SimpleNamespace(job=None, finished=True))
            self.assertTrue((running / "tmp" / "x").exists())        # still running: left alone
            self.assertIn("Removed 0 files", out.getvalue())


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
