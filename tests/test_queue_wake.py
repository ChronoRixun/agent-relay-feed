# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 ChronoRixun
"""Jobs queued behind a quiet window start when it ends: however it is given back, and when it runs out by itself
with nobody around (the queue watcher)."""
import json
import os
import time
from unittest.mock import patch

import delegate as D
import leases
from tests import test_planboard as TP


class Base(TP.Base):
    def setUp(self):
        super().setUp()
        self.quiet = []
        self.spawned = []
        for p in (patch.object(D, "quiet_rows", lambda now=None: list(self.quiet)),
                  patch.object(D, "spawn_runner", lambda jd, meta: self.spawned.append(jd.name))):
            p.start()
            self.addCleanup(p.stop)

    def queued(self, name):
        jd = self.job(name, state="queued", queued=time.time())
        meta = json.loads((jd / "meta.json").read_text(encoding="utf-8"))
        meta.update(backend="codex", ignore_quiet=False, started_by=None, cwd=str(self.td))
        (jd / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
        return jd

    def hold_quiet(self, minutes):
        self.quiet = [dict(holder="timing", granted=True, kinds=["build"], until=time.time() + minutes * 60)]


class QueueWatchTests(Base):
    def test_it_sleeps_until_the_window_runs_out_then_starts_the_queue_and_stops(self):
        self.queued("j-held")
        self.hold_quiet(3)
        wait = D.queue_watch_step()
        self.assertEqual(self.spawned, [])
        self.assertTrue(180 <= wait <= 183, wait)          # until the window ends, not every few seconds
        self.hold_quiet(60)
        self.assertEqual(D.queue_watch_step(), D.QUEUE_WATCH_MAX_S)
        self.quiet = []                                     # the window ran out; nobody released it
        self.assertIsNone(D.queue_watch_step())
        self.assertEqual(self.spawned, ["j-held"])

    def test_one_watcher_at_a_time_and_it_cleans_up(self):
        self.queued("j-q")
        with patch.object(D, "spawn_detached", return_value="wmi") as spawn, patch.object(D, "QUEUE_WATCH", True):
            self.assertEqual(D.ensure_queue_watch(), "wmi")
            spawn.assert_called_once()
            self.assertEqual(spawn.call_args[0][0][-1], "_queue_watch")
            D.save_json(self.td / D.QUEUE_WATCH_FILE, dict(runner_pid=os.getpid(), started=time.time()))
            self.assertIsNone(D.ensure_queue_watch())      # this process is alive: it watches already
            spawn.assert_called_once()
        self.assertIsNone(D.ensure_queue_watch())          # off (as in the tests): never starts one
        with patch.object(D, "queue_watch_step", return_value=None):
            D.cmd_queue_watch(None)
        self.assertFalse((self.td / D.QUEUE_WATCH_FILE).exists())


class ReleaseWakesTests(Base):
    def test_giving_a_quiet_window_back_in_any_way_wakes_the_queue(self):
        for resource in (None, leases.QUIET):                # `release --as x` and `release quiet --as x`
            with patch.object(D.leases, "release", return_value=[leases.QUIET]), \
                    patch.object(D, "start_ready") as wake:
                D.free_slots("timing", resource)
            wake.assert_called_once()
        with patch.object(D.leases, "release", return_value=["build"]), patch.object(D, "start_ready") as wake:
            D.free_slots("builder", "build")                 # an ordinary slot: nothing to wake
        wake.assert_not_called()

    def test_a_queued_job_starts_once_the_window_is_released(self):
        self.queued("j-after-quiet")
        self.hold_quiet(30)
        D.start_ready()
        self.assertEqual(self.spawned, [])
        self.quiet = []
        with patch.object(D.leases, "release", return_value=[leases.QUIET]):
            D.free_slots("timing")
        self.assertEqual(self.spawned, ["j-after-quiet"])


class LimitTests(Base):
    def test_up_to_the_limit_and_only_while_the_memory_floor_holds(self):
        for n in range(4):
            self.queued(f"j-{n}")
        with patch.dict(D.CONFIG, queue_max_running=6, queue_min_free_gib=16), \
                patch("procinfo.free_ram_gib", return_value=18.5):
            D.start_ready()
        self.assertEqual(self.spawned, ["j-0", "j-1"])          # 18.5 - 1 >= 16, 18.5 - 2 >= 16, 18.5 - 3 < 16
        with patch.dict(D.CONFIG, queue_max_running=6, queue_min_free_gib=16), \
                patch("procinfo.free_ram_gib", return_value=None):
            D.start_ready()                                     # unknown: does not hold the queue back
        self.assertEqual(self.spawned, ["j-0", "j-1", "j-2", "j-3"])

    def test_the_limit_counts_every_running_job(self):
        for n in range(3):
            self.job(f"r-{n}", state="running", runner_pid=os.getpid())
        self.queued("j-wait")
        with patch.dict(D.CONFIG, queue_max_running=3), patch.object(D, "runner_alive", lambda st: True):
            D.start_ready()
            self.assertEqual(self.spawned, [])
        with patch.dict(D.CONFIG, queue_max_running=6), patch.object(D, "runner_alive", lambda st: True):
            D.start_ready()
        self.assertEqual(self.spawned, ["j-wait"])


if __name__ == "__main__":
    import unittest
    unittest.main()
