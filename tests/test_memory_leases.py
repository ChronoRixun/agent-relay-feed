# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 ChronoRixun
"""Memory-aware leases: a slot is refused while free RAM or graphics memory, less what recently granted holders and
this request will use, would drop below the resource's floor."""
import contextlib
import io
import json
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import delegate as D
import delegate_config as C
import procinfo
from tests.helpers import temporary_directory
from tests.test_phase import make_job

GAME = dict(game=dict(slots=4, min_free_gib=16, default_gib=6, min_free_vram_gib=3, default_vram_gib=2),
            desktop=dict(slots=1))


class MemoryLeaseTests(unittest.TestCase):
    def setUp(self):
        self._td = temporary_directory()
        self.td = Path(self._td.__enter__())
        self.addCleanup(self._td.__exit__, None, None, None)
        self.ram, self.vram = 30.0, 10.0
        for p in (patch.multiple(D, DELEGATE_ROOT=self.td, JOBS_ROOT=self.td / "jobs", AGENTS_ROOT=self.td / "agents",
                                 owner_programs=lambda names: [], ASK_POLL_S=0.05),
                  patch.object(procinfo, "free_ram_gib", lambda: self.ram),
                  patch.object(procinfo, "free_vram_gib", lambda timeout=10: self.vram),
                  patch.dict(D.CONFIG, resources=GAME, compiler_processes=[])):
            p.start()
            self.addCleanup(p.stop)

    def lease(self, holder, resource="game", job=None, **kw):
        args = dict(job=job, holder=None if job else holder, wait=0, count=1, max_minutes=None, kinds=None,
                    resource=resource, gib=None, vram_gib=None, floor=None)
        args.update(kw)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            D.cmd_lease(SimpleNamespace(**args))
        return out.getvalue().strip().splitlines()[-1]

    def test_a_second_game_waits_while_the_first_is_loading(self):
        self.assertTrue(self.lease("show21", gib=8).startswith("GRANTED"))
        # 30 GiB free, 8 reserved by show21 (still loading), 6 by default for this one: 16 left, at the floor
        self.assertTrue(self.lease("show22").startswith("GRANTED"))
        third = self.lease("show23")
        self.assertTrue(third.startswith("NOT YET"), third)
        self.assertIn("free RAM would drop to 10.0 GiB, below the 16 GiB floor for game", third)
        self.assertIn("still loading: show21 8 GiB", third)

    def test_estimates_count_only_while_loading(self):
        self.lease("show21", gib=8)
        state = json.loads((self.td / "leases.json").read_text(encoding="utf-8"))
        for e in state["game"]:
            e["granted"] -= 600                         # granted 10 minutes ago: its RAM is in the measurement now
        (self.td / "leases.json").write_text(json.dumps(state), encoding="utf-8")
        self.ram = 22.0
        self.assertTrue(self.lease("show22").startswith("GRANTED"))      # 22 - 6 = 16
        self.ram = 21.0
        self.assertTrue(self.lease("show23").startswith("NOT YET"))      # 21 - 6 (show22 loading) - 6 < 16

    def test_a_lower_floor_for_one_request_and_graphics_memory(self):
        self.ram = 20.0
        self.assertTrue(self.lease("ps4port", floor=8, gib=6).startswith("GRANTED"))
        self.assertTrue(self.lease("show26").startswith("NOT YET"))      # 20 - 6 - 6 < 16
        self.ram, self.vram = 60.0, 4.0
        refused = self.lease("show24", vram_gib=2)
        self.assertIn("free graphics memory would drop to 0.0 GiB, below the 3 GiB floor", refused)

    def test_unreadable_memory_and_resources_without_floors_block_nothing(self):
        self.ram = self.vram = None
        self.assertTrue(self.lease("a").startswith("GRANTED"))
        self.assertTrue(self.lease("b").startswith("GRANTED"))
        self.ram = 0.5
        self.assertTrue(self.lease("c", resource="desktop").startswith("GRANTED"))

    def test_the_board_shows_estimates_and_free_memory(self):
        self.lease("show21", gib=8, vram_gib=3)
        text = "\n".join(D.slot_lines())
        self.assertIn("show21 (", text)
        self.assertIn("8 GiB + 3 GiB graphics", text)
        self.assertIn("memory: 30.0 GiB RAM free (floor 16); 10.0 GiB graphics memory free (floor 3)", text)
        game = next(r for r in D.slots_data()["resources"] if r["name"] == "game")
        self.assertEqual((game["held"][0]["gib"], game["held"][0]["vram_gib"]), (8.0, 3.0))
        self.assertEqual(game["memory"][0]["floor"], 16.0)

    def test_a_sandboxed_workers_flags_reach_its_runner(self):
        jd, meta = make_job(self.td, "job-w")
        tail = D.ActivityTail(meta, jd)
        with patch.object(D, "take_slot", return_value=dict(ok=True)) as take:
            tail.worker_said('python "D:/x/delegate.py" lease --job job-w game --gib 7 --floor 8', starting=True)
        self.assertEqual(take.call_args.kwargs, dict(count=1, gib=7.0, floor=8.0))

    def test_workers_are_told_about_estimates(self):
        self.assertIn("game also checks free memory", D.resource_rules("job-7"))
        with patch.dict(D.CONFIG, resources=dict(desktop=dict(slots=1))):
            self.assertNotIn("free memory", D.resource_rules("job-7"))

    def test_config_values(self):
        self.assertTrue(C._valid("resources", GAME))
        self.assertFalse(C._valid("resources", dict(game=dict(slots=4, min_free_gib="16"))))
        self.assertFalse(C._valid("resources", dict(game=dict(slots=4, default_gib=-1))))


@unittest.skipUnless(D.os.name == "nt", "reads Windows memory")
class LiveMemoryTests(unittest.TestCase):
    def test_free_ram_is_read(self):
        free = procinfo.free_ram_gib()
        self.assertIsNotNone(free)
        self.assertGreater(free, 0)


if __name__ == "__main__":
    unittest.main()
