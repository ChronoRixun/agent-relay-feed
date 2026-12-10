# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 ChronoRixun
"""Workers in a job object: what they start, even detached, is stopped with them (Windows only).
These start real, short-lived Python processes; nothing is sent to any provider."""
import argparse
import contextlib
import os
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import delegate as D
import workerjob as W
from tests.helpers import temporary_directory
from tests.test_phase import make_job

DETACHED = 0x00000008 | 0x00000200          # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
SLEEPER = "import sys, time, pathlib\np = pathlib.Path(sys.argv[1]); p.write_text('started')\n" \
          "time.sleep(float(sys.argv[2]))\np.write_text('survived')\n"
# a stand-in worker: starts a detached grandchild (like `nohup game &` from a shell that then ends)
WORKER = "import subprocess, sys, time\nsubprocess.Popen([sys.executable, sys.argv[1], sys.argv[2], '4'], " \
         f"creationflags={DETACHED})\ntime.sleep(float(sys.argv[3]))\n"


def wait_for(path, text, seconds=10):
    end = time.time() + seconds
    while time.time() < end:
        if path.exists() and path.read_text() == text:
            return True
        time.sleep(0.1)
    return False


@unittest.skipUnless(os.name == "nt", "job objects are a Windows feature; elsewhere the process group is used")
class WorkerJobTests(unittest.TestCase):
    def setUp(self):
        self._td = temporary_directory()
        self.td = Path(self._td.__enter__())
        self.addCleanup(self._td.__exit__, None, None, None)
        (self.td / "sleeper.py").write_text(SLEEPER, encoding="utf-8")
        (self.td / "worker.py").write_text(WORKER, encoding="utf-8")
        self.marker = self.td / "grandchild.txt"

    def worker(self, runs_for):
        return [sys.executable, str(self.td / "worker.py"), str(self.td / "sleeper.py"), str(self.marker), str(runs_for)]

    def test_a_detached_grandchild_ends_when_the_job_is_closed(self):
        proc, job = W.WorkerJob.start(self.worker(0.5), creationflags=D.CREATE_NO_WINDOW)
        self.addCleanup(job.close)
        proc.wait(timeout=30)
        self.assertTrue(wait_for(self.marker, "started"))
        self.assertGreaterEqual(job.active(), 1)          # the worker has exited, its grandchild has not
        job.close()
        time.sleep(5)
        self.assertEqual(self.marker.read_text(), "started")

    def test_stop_ends_the_worker_and_everything_it_started(self):
        proc, job = W.WorkerJob.start(self.worker(30), creationflags=D.CREATE_NO_WINDOW)
        self.addCleanup(job.close)
        self.assertTrue(wait_for(self.marker, "started"))
        job.stop()
        proc.wait(timeout=10)
        time.sleep(5)
        self.assertEqual(self.marker.read_text(), "started")
        self.assertEqual(job.active(), 0)

    def test_breaking_away_is_refused(self):
        proc, job = W.WorkerJob.start([sys.executable, "-c", (
            "import subprocess, sys\n"
            "try:\n"
            "    subprocess.Popen([sys.executable, '-c', 'pass'], creationflags=0x01000000).wait()\n"
            "    sys.exit(0)\n"
            "except OSError:\n"
            "    sys.exit(3)\n")], creationflags=D.CREATE_NO_WINDOW)
        self.addCleanup(job.close)
        self.assertEqual(proc.wait(timeout=30), 3)

    def test_the_runner_stops_what_a_kimi_worker_left_running_and_says_so(self):
        with patch.multiple(D, JOBS_ROOT=self.td / "jobs", AGENTS_ROOT=self.td / "agents", DELEGATE_ROOT=self.td,
                            POLL_S=0.2, build_kimi_cmd=lambda meta, jd, prompt: self.worker(0.5)), \
                patch.object(D.notify, "send", return_value=[]):
            jd, meta = make_job(self.td, "job-k", backend="kimi")
            meta.update(mode="write", cwd=str(self.td), add_dirs=[], max_minutes=5, job_id="job-k")
            D.save_json(jd / "meta.json", meta)
            (jd / "status.json").unlink()
            (jd / "prompt.md").write_text("task", encoding="utf-8")
            (self.td / "agents" / "example" / "reports").mkdir(parents=True)
            D.cmd_runner(argparse.Namespace(jobdir=str(jd)))
        time.sleep(5)
        self.assertEqual(self.marker.read_text(), "started")
        # the count depends on helper processes Windows starts alongside (a console host, a launcher)
        self.assertRegex(Path(meta["activity_file"]).read_text(), r"bridge: stopped \d+ process(es)? the worker left running")

    def test_cancel_stops_a_detached_grandchild_too(self):
        with patch.multiple(D, JOBS_ROOT=self.td / "jobs", AGENTS_ROOT=self.td / "agents", DELEGATE_ROOT=self.td,
                            POLL_S=0.2, build_kimi_cmd=lambda meta, jd, prompt: self.worker(60)), \
                patch.object(D.notify, "send", return_value=[]):
            jd, meta = make_job(self.td, "job-c", backend="kimi")
            meta.update(mode="write", cwd=str(self.td), add_dirs=[], max_minutes=5, job_id="job-c")
            D.save_json(jd / "meta.json", meta)
            (jd / "status.json").unlink()
            (jd / "prompt.md").write_text("task", encoding="utf-8")
            (self.td / "agents" / "example" / "reports").mkdir(parents=True)

            def cancel_once_started():
                if wait_for(self.marker, "started"):
                    (jd / "cancel.flag").write_text("now", encoding="utf-8")
            threading.Thread(target=cancel_once_started, daemon=True).start()
            D.cmd_runner(argparse.Namespace(jobdir=str(jd)))
            self.assertEqual(D.load_json(jd / "status.json")["state"], "cancelled")
        time.sleep(5)
        self.assertEqual(self.marker.read_text(), "started")


class FallbackTests(unittest.TestCase):
    def test_elsewhere_it_is_a_plain_process(self):
        with patch.object(W.os, "name", "posix"), patch.object(W.subprocess, "Popen") as popen:
            proc, job = W.WorkerJob.start(["worker"], cwd="/work")
        self.assertIsNone(job)
        popen.assert_called_once_with(["worker"], cwd="/work")


if __name__ == "__main__":
    unittest.main()
