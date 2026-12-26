# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 ChronoRixun
"""Stopping a job ends its own processes and nothing else, even when Windows has given a process number out again."""
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import delegate as D
import procinfo
from tests.helpers import temporary_directory


class FamilyTests(unittest.TestCase):
    def test_a_stranger_whose_dead_parent_had_the_number_is_not_family(self):
        processes = {
            100: (4, 50, "worker.exe"),          # the job's process
            101: (100, 60, "shell.exe"),         # its child
            102: (101, 70, "game.exe"),          # its grandchild
            200: (100, 10, "browser.exe"),       # started long before 100, by a process whose number 100 later got
            201: (200, 20, "browser.exe"),       # the stranger's own child
            202: (101, None, "protected.exe"),   # no readable creation time: never taken on trust
            300: (4, 40, "explorer.exe"),
        }
        members, strangers = procinfo.family(processes, 100)
        self.assertEqual(members, [100, 101, 102])
        self.assertEqual(sorted(strangers), [200, 202])
        self.assertEqual(procinfo.family(processes, 999), ([], []))


@unittest.skipUnless(os.name == "nt", "Windows processes")
class EndFamilyTests(unittest.TestCase):
    def start_family(self, td):
        """A root that starts a child that starts a grandchild, all sleeping; returns (root Popen, [three pids])."""
        pids = Path(td) / "pids.txt"
        grandchild = "import os,time; open(r'%s','a').write(str(os.getpid())+'\\n'); time.sleep(60)" % pids
        child = ("import os,subprocess,sys,time; open(r'%s','a').write(str(os.getpid())+'\\n'); "
                 "subprocess.Popen([sys.executable,'-c',%r]); time.sleep(60)" % (pids, grandchild))
        root = ("import os,subprocess,sys,time; open(r'%s','a').write(str(os.getpid())+'\\n'); "
                "subprocess.Popen([sys.executable,'-c',%r]); time.sleep(60)" % (pids, child))
        proc = subprocess.Popen([sys.executable, "-c", root])
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        deadline = time.time() + 30
        while time.time() < deadline:
            if pids.exists() and len(pids.read_text().split()) == 3:
                break
            time.sleep(0.1)
        found = [int(p) for p in pids.read_text().split()]
        self.assertEqual(len(found), 3)
        return proc, found

    def alive(self, pid):
        return procinfo.snapshot().get(pid) is not None

    def stranger(self):
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(lambda: proc.poll() is None and proc.kill())
        time.sleep(0.5)
        return proc

    def test_a_stopped_job_leaves_nothing_of_its_own_and_spares_the_stranger(self):
        stranger = self.stranger()                      # started first: older than the job's root
        with temporary_directory() as td:
            root, family_pids = self.start_family(td)
            real = procinfo.snapshot

            def with_stale_parent():
                processes = real()
                ppid, created, name = processes[stranger.pid]
                processes[stranger.pid] = (root.pid, created, name)     # its parent's number, given out again
                return processes

            notes = []
            with patch.object(procinfo, "snapshot", with_stale_parent):
                result = D.kill_tree(root.pid, notes)
            time.sleep(0.5)
            self.assertEqual(sorted(p for p, _n in result["ended"]), sorted(family_pids))
            for pid in family_pids:
                self.assertFalse(self.alive(pid), pid)
            self.assertIsNone(stranger.poll())          # the stranger still runs
            self.assertIn(stranger.pid, [p for p, _n in result["spared"]])
            self.assertIn(f"({stranger.pid})", notes[0])
            self.assertTrue(notes[0].startswith("left running, not proven to be this job's own"))

    def test_a_reused_root_number_ends_nothing(self):
        stranger = self.stranger()
        created = procinfo.snapshot()[stranger.pid][1]
        result = procinfo.end_family(stranger.pid, root_created=created + 1)    # not the process we started
        self.assertEqual(result["ended"], [])
        self.assertIsNone(stranger.poll())

    def test_the_bridge_never_walks_a_tree_by_number(self):
        source = Path(D.__file__).read_text(encoding="utf-8")
        self.assertNotIn('"/T"', source)
        self.assertNotIn("'/T'", source)


if __name__ == "__main__":
    unittest.main()
