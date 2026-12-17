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
        self.ram = 30.0
        self.assertTrue(self.lease("game-a", gib=8).startswith("GRANTED"))       # 30 free >= 16
        # game-a is still loading: 30 - 8 = 22 >= 16, so game-b may start too
        self.assertTrue(self.lease("game-b").startswith("GRANTED"))
        third = self.lease("game-c")                    # 30 - 8 - 6 (game-b's default) = 16: still allowed
        self.assertTrue(third.startswith("GRANTED"), third)
        fourth = self.lease("game-d")                   # 30 - 8 - 6 - 6 = 10 < 16
        self.assertTrue(fourth.startswith("NOT YET"), fourth)
        self.assertIn("free RAM is 10.0 GiB once the programs still loading take theirs (30.0 GiB free now; "
                      "still loading: game-a 8 GiB", fourth)
        self.assertIn("below the 16 GiB a launch needs for game", fourth)

    def test_estimates_count_only_while_loading(self):
        self.ram = 20.0
        self.lease("game-a", gib=8)
        self.assertTrue(self.lease("game-b").startswith("NOT YET"))       # 20 - 8 < 16 while game-a loads
        state = json.loads((self.td / "leases.json").read_text(encoding="utf-8"))
        for e in state["game"]:
            e["granted"] -= 600                         # granted 10 minutes ago: its RAM is in the measurement now
        (self.td / "leases.json").write_text(json.dumps(state), encoding="utf-8")
        self.assertTrue(self.lease("game-b").startswith("GRANTED"))       # 20 >= 16
        self.ram = 17.0
        self.assertTrue(self.lease("game-c").startswith("NOT YET"))       # 17 - 6 (game-b loading) < 16

    def test_a_lower_floor_for_one_request_and_graphics_memory(self):
        self.ram = 11.2                                  # today's figure: one lighter game running
        self.assertTrue(self.lease("big-run", gib=10).startswith("NOT YET"))         # needs 16 before launch
        self.assertTrue(self.lease("light-a", gib=6, floor=8).startswith("GRANTED"))  # needs 8 before launch
        self.assertTrue(self.lease("light-b", gib=6, floor=8).startswith("NOT YET"))  # 11.2 - 6 loading < 8
        self.ram, self.vram = 60.0, 2.5
        refused = self.lease("game-d", vram_gib=2)
        self.assertIn("free graphics memory is", refused)
        self.assertIn("below the 3 GiB a launch needs for game", refused)

    def test_unreadable_memory_and_resources_without_floors_block_nothing(self):
        self.ram = self.vram = None
        self.assertTrue(self.lease("a").startswith("GRANTED"))
        self.assertTrue(self.lease("b").startswith("GRANTED"))
        self.ram = 0.5
        self.assertTrue(self.lease("c", resource="desktop").startswith("GRANTED"))

    def test_the_board_shows_estimates_and_free_memory(self):
        self.lease("game-a", gib=8, vram_gib=3)
        text = "\n".join(D.slot_lines())
        self.assertIn("game-a (", text)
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
