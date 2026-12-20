# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 ChronoRixun
"""Pruning old job folders (retention.py and `delegate.py prune` / `keep`)."""
import contextlib
import io
import json
import os
import stat
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import delegate as D
import delegate_config
import retention
from tests.helpers import temporary_directory

DAY = 86400
NOW = time.time()


def job(root, name, state="done", age_days=30, resume=None, tmp=b"", git=False, pin=False):
    jd = Path(root) / "jobs" / name
    jd.mkdir(parents=True)
    meta = dict(job_id=name, created=NOW - age_days * DAY - 60)
    if resume:
        meta["resume_job"] = resume
    (jd / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    st = dict(state=state, started=NOW - age_days * DAY - 60)
    if state != "running":
        st["finished"] = NOW - age_days * DAY
    (jd / "status.json").write_text(json.dumps(st), encoding="utf-8")
    (jd / "result.md").write_text("the record", encoding="utf-8")
    if tmp:
        (jd / "tmp" / "sub").mkdir(parents=True)
        (jd / "tmp" / "sub" / "big.bin").write_bytes(tmp)
    if git:
        (jd / "tmp" / "repo" / ".git").mkdir(parents=True)
    if pin:
        (jd / retention.KEEP_FLAG).write_text("x", encoding="utf-8")
    return jd


def status(jd):
    return json.loads((Path(jd) / "status.json").read_text(encoding="utf-8"))


def actions(rows):
    return {r["job"]: (r["action"], r["reason"]) for r in rows}


class PlanTests(unittest.TestCase):
    def test_what_goes_what_stays_and_what_loses_only_its_temp_folder(self):
        with temporary_directory() as td:
            j = lambda n: f"20261101-000000-gpt-luna-med-{n}"
            job(td, j("0001"))                                         # old, nothing needs it
            job(td, j("0002"), age_days=2)                             # recent
            job(td, j("0003"), state="running")                        # not finished
            job(td, j("0004"), pin=True)                               # marked to keep
            job(td, j("0005"), git=True)                               # a repository inside
            job(td, j("0006"), tmp=b"x" * 10)                          # resumed by a recent job
            job(td, j("0007"), resume=j("0006"), age_days=1)
            job(td, j("0008"), tmp=b"x")                               # named in a note
            job(td, j("0009"), tmp=b"x")                               # a note points into its temp folder
            job(td, j("000a"))                                         # named, but no temp folder
            job(td, j("000b"), tmp=b"x")                               # resumed by a pinned job, via a chain
            job(td, j("000c"), resume=j("000b"))
            job(td, j("000d"), resume=j("000c"), pin=True)
            rows = actions(retention.plan(Path(td) / "jobs", 7, status, D.TERMINAL,
                                          named={j("0008"), j("0009"), j("000a")}, into_tmp={j("0009")}, now=NOW))
            self.assertEqual(rows[j("0001")][0], "delete")
            self.assertEqual(rows[j("0002")], ("keep", "finished within 7 days"))
            self.assertEqual(rows[j("0003")], ("keep", "not finished"))
            self.assertEqual(rows[j("0004")], ("keep", "marked to keep"))
            self.assertEqual(rows[j("0005")], ("keep", "a git repository inside"))
            self.assertEqual(rows[j("0006")], ("empty-tmp", "resumed by a newer job"))
            self.assertEqual(rows[j("0008")], ("empty-tmp", "named in a note"))
            self.assertEqual(rows[j("0009")], ("keep", "a note points into its temp folder"))
            self.assertEqual(rows[j("000a")], ("keep", "named in a note"))
            self.assertEqual(rows[j("000b")][0], "empty-tmp")
            self.assertEqual(rows[j("000c")][0], "keep")        # resumed, no temp folder

    def test_a_job_id_is_found_however_the_text_runs_on(self):
        ids = retention.candidates("20261219-012822-nous-deepseek-flash-1214-67db-notes")
        self.assertIn("20261219-012822-nous-deepseek-flash-1214-67db", ids)
        self.assertIn("20261219-012822-nous-deepseek-flash-1214", ids)     # harmless: no job has that name
        self.assertIn("20261219-012822-gpt-luna-med-67db",
                      retention.candidates("20261219-012822-gpt-luna-med-67db."))


class NoteTests(unittest.TestCase):
    def test_notes_are_read_from_wildcard_folders_near_the_top_only(self):
        with temporary_directory() as td:
            root = Path(td)
            a = "20261101-000000-gpt-luna-med-aaaa"
            b = "20261101-000000-gpt-luna-med-bbbb"
            c = "20261101-000000-gpt-luna-med-cccc"
            d = "20261101-000000-gpt-luna-med-dddd"
            e = "20261101-000000-gpt-luna-med-eeee"
            (root / "p1" / "notes").mkdir(parents=True)
            (root / "p1" / "notes" / "log.md").write_text(f"see {a} and ~/jobs/{b}/tmp/out.txt", encoding="utf-8")
            deep = root / "p1" / "notes" / "x" / "y" / "z" / "w"
            deep.mkdir(parents=True)
            (deep / "copy.md").write_text(c, encoding="utf-8")                 # too deep: a copy
            (root / "p1" / "notes" / "node_modules").mkdir()
            (root / "p1" / "notes" / "node_modules" / "r.md").write_text(d, encoding="utf-8")
            (root / "p1" / "notes" / "data.json").write_text(d, encoding="utf-8")  # not a note
            (root / "p1" / "HANDOFF.md").write_text(f"also {e}", encoding="utf-8")
            (root / "p1" / "build.log").write_text(d, encoding="utf-8")
            named, into_tmp = retention.note_refs([str(root / "*" / "notes"), str(root / "*" / "*.md"),
                                                   str(root / "*" / "*.log")])
            self.assertIn(e, named)
            self.assertIn(a, named)
            self.assertIn(b, named)
            self.assertNotIn(c, named)
            self.assertNotIn(d, named)
            self.assertEqual(into_tmp, {b})


class ApplyTests(unittest.TestCase):
    def setUp(self):
        self._td = temporary_directory()
        self.td = Path(self._td.__enter__())
        self.addCleanup(self._td.__exit__, None, None, None)
        for p in (patch.multiple(D, DELEGATE_ROOT=self.td, JOBS_ROOT=self.td / "jobs"),
                  patch.dict(D.CONFIG, job_retention_days=0, prune_note_dirs=[str(self.td / "notes")])):
            p.start()
            self.addCleanup(p.stop)

    def run_prune(self, **kw):
        args = dict(days=7, delete=False, list=False, auto=False)
        args.update(kw)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            D.cmd_prune(SimpleNamespace(**args))
        return buf.getvalue()

    def test_a_dry_run_changes_nothing_and_delete_does_what_it_said(self):
        old = job(self.td, "20261101-000000-gpt-luna-med-0001", tmp=b"x" * 2048)
        named = job(self.td, "20261101-000000-gpt-luna-med-0002", tmp=b"y" * 4096)
        ro = named / "tmp" / "sub" / "big.bin"
        os.chmod(ro, stat.S_IREAD)                          # git object files are read-only
        recent = job(self.td, "20261101-000000-gpt-luna-med-0003", age_days=1, tmp=b"z")
        (self.td / "notes").mkdir()
        (self.td / "notes" / "n.md").write_text(f"evidence: {named.name}", encoding="utf-8")
        text = self.run_prune(list=True)
        self.assertIn("delete 1 job folders", text)
        self.assertIn("empty the temp folder of 1 jobs", text)
        self.assertIn("DELETE    20261101-000000-gpt-luna-med-0001", text)
        self.assertIn("Nothing was changed", text)
        self.assertTrue(old.exists() and (named / "tmp").exists())
        text = self.run_prune(delete=True)
        self.assertIn("Deleted 1 job folder and emptied 1 temp folder", text)
        self.assertFalse(old.exists())
        self.assertFalse((named / "tmp").exists())
        self.assertTrue((named / "result.md").exists())
        self.assertTrue((recent / "tmp").exists())
        self.assertFalse(any((self.td / "pruning").iterdir()))
        log = [json.loads(l) for l in (self.td / "prune.log").read_text(encoding="utf-8").splitlines()]
        self.assertEqual({(e["job"][-4:], e["action"]) for e in log}, {("0001", "delete"), ("0002", "empty-tmp")})
        stamp = json.loads((self.td / D.PRUNE_STAMP).read_text(encoding="utf-8"))
        self.assertEqual((stamp["deleted"], stamp["emptied"]), (1, 1))
        self.assertFalse((self.td / "prune.lock").exists())

    def test_a_job_that_changed_since_the_plan_is_skipped(self):
        jd = job(self.td, "20261101-000000-gpt-luna-med-0001")
        rows = retention.plan(self.td / "jobs", 7, status, D.TERMINAL, now=NOW)
        (jd / retention.KEEP_FLAG).write_text("x", encoding="utf-8")
        done = retention.apply(rows, self.td / "jobs", self.td / "pruning", self.td / "prune.log", status,
                               D.TERMINAL, D.clean_temp)
        self.assertEqual(done["deleted"], 0)
        self.assertEqual(done["skipped"][0][1], "it was marked to keep")
        self.assertTrue(jd.exists())

    def test_a_second_prune_does_not_run_beside_the_first(self):
        job(self.td, "20261101-000000-gpt-luna-med-0001")
        (self.td / "prune.lock").write_text("1", encoding="utf-8")
        with self.assertRaises(SystemExit):
            self.run_prune(delete=True)
        self.run_prune(auto=True)                           # the background one just leaves
        self.assertTrue((self.td / "jobs" / "20261101-000000-gpt-luna-med-0001").exists())

    def test_without_days_it_refuses(self):
        with self.assertRaises(SystemExit):
            self.run_prune(days=None)
        with self.assertRaises(SystemExit):
            self.run_prune(days=0.5)

    def test_keep_and_undo(self):
        jd = job(self.td, "20261101-000000-gpt-luna-med-0001")
        with contextlib.redirect_stdout(io.StringIO()):
            D.cmd_keep(SimpleNamespace(job=jd.name, undo=False))
            self.assertTrue((jd / retention.KEEP_FLAG).exists())
            D.cmd_keep(SimpleNamespace(job=jd.name, undo=True))
        self.assertFalse((jd / retention.KEEP_FLAG).exists())
        with self.assertRaises(SystemExit):
            D.cmd_keep(SimpleNamespace(job="..", undo=False))
        with self.assertRaises(SystemExit):
            D.cmd_keep(SimpleNamespace(job="../jobs", undo=False))

    def test_the_daily_prune_starts_once_a_day_only_when_configured_and_never_in_a_quiet_window(self):
        started = []
        with patch.object(D, "spawn_detached", lambda cmd, cwd: started.append(cmd) or "wmi"), \
                patch.object(D, "quiet_rows", lambda now=None: []):
            D.maybe_auto_prune()
            self.assertEqual(started, [])                       # off by default
            with patch.dict(D.CONFIG, job_retention_days=7):
                D.maybe_auto_prune()
                D.maybe_auto_prune()                            # the stamp holds it for a day
                self.assertEqual(len(started), 1)
                self.assertEqual(started[0][-2:], ["prune", "--auto"])
                stamp = self.td / D.PRUNE_STAMP
                stamp.write_text(json.dumps(dict(last=time.time() - 2 * DAY)), encoding="utf-8")
                with patch.object(D, "quiet_rows", lambda now=None: [dict(granted=True, holder="t")]):
                    D.maybe_auto_prune()
                self.assertEqual(len(started), 1)
                D.maybe_auto_prune()
                self.assertEqual(len(started), 2)


class ConfigTests(unittest.TestCase):
    def test_retention_settings_are_checked(self):
        ok = delegate_config._valid
        self.assertTrue(ok("job_retention_days", 0))
        self.assertTrue(ok("job_retention_days", 7))
        self.assertFalse(ok("job_retention_days", 0.5))
        self.assertFalse(ok("job_retention_days", True))
        self.assertTrue(ok("prune_note_dirs", ["~/x/*/notes"]))
        self.assertFalse(ok("prune_note_dirs", "~/x"))


if __name__ == "__main__":
    unittest.main()
