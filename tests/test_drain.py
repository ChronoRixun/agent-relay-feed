# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 ChronoRixun
"""Draining for a long waiter: a request for many slots is not starved by a stream of small leases, unless it could
not fit even with every holder gone (the owner's own load), in which case nothing is held back for it."""
import contextlib
import io
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import delegate as D
import delegate_config as C
import procinfo
from tests.helpers import temporary_directory

GAME = dict(game=dict(slots=4, min_free_gib=16, default_gib=6, drain_after_minutes=20))


class DrainTests(unittest.TestCase):
    def setUp(self):
        self._td = temporary_directory()
        self.td = Path(self._td.__enter__())
        self.addCleanup(self._td.__exit__, None, None, None)
        self.ram = 40.0
        for p in (patch.multiple(D, DELEGATE_ROOT=self.td, JOBS_ROOT=self.td / "jobs", AGENTS_ROOT=self.td / "agents",
                                 owner_programs=lambda names: [], ASK_POLL_S=0.05),
                  patch.object(procinfo, "free_ram_gib", lambda: self.ram),
                  patch.object(procinfo, "free_vram_gib", lambda timeout=10: None),
                  patch.dict(D.CONFIG, resources=GAME, compiler_processes=[])):
            p.start()
            self.addCleanup(p.stop)

    def lease(self, holder, **kw):
        args = dict(job=None, holder=holder, wait=0, count=1, max_minutes=None, kinds=None, resource="game",
                    gib=None, vram_gib=None, floor=None)
        args.update(kw)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            D.cmd_lease(SimpleNamespace(**args))
        return out.getvalue().strip().splitlines()[-1]

    def release(self, holder):
        with contextlib.redirect_stdout(io.StringIO()):
            D.cmd_release(SimpleNamespace(job=None, holder=holder, resource="game"))

    def age(self, holder=None, minutes=25, granted=True):
        """Make waits (and, with granted, grants) look older, as if time had passed."""
        path = self.td / "leases.json"
        state = json.loads(path.read_text(encoding="utf-8"))
        for name, w in (state.get("_waiting") or {}).get("game", {}).items():
            if holder is None or name == holder:
                w["since"] -= minutes * 60
        if granted:
            for e in state.get("game") or []:
                e["granted"] = e.get("granted", e["t"]) - minutes * 60
        path.write_text(json.dumps(state), encoding="utf-8")

    def test_a_long_waiter_is_drained_for_and_then_granted(self):
        self.assertTrue(self.lease("game-a", gib=6).startswith("GRANTED"))
        self.assertTrue(self.lease("game-b", gib=6).startswith("GRANTED"))
        self.assertTrue(self.lease("big-run", count=4, gib=10).startswith("NOT YET"))
        self.age()
        small = self.lease("game-c", gib=6)
        self.assertIn("draining game for big-run (waiting 25m", small)
        self.assertIn("needs 4 slots", small)
        self.assertIn("DRAINING for big-run", "\n".join(D.slot_lines()))
        self.assertEqual(next(r for r in D.slots_data()["resources"] if r["name"] == "game")["draining"], "big-run")
        self.assertTrue(self.lease("big-run", count=4, gib=10).startswith("NOT YET"))     # holders still in
        self.assertTrue(self.lease("game-a", gib=6).startswith("GRANTED"))               # a holder may renew
        self.release("game-a")
        self.release("game-b")
        self.assertTrue(self.lease("big-run", count=4, gib=10).startswith("GRANTED"))
        self.assertNotIn("DRAINING", "\n".join(D.slot_lines()))

    def test_nothing_is_held_back_for_a_waiter_that_could_not_fit_anyway(self):
        self.assertTrue(self.lease("game-a", gib=1).startswith("GRANTED"))
        self.ram = 3.0                                  # the owner's own load
        self.assertTrue(self.lease("big-run", count=4, gib=10).startswith("NOT YET"))
        self.age()
        self.ram = 9.0                                  # 9 + 1 given back by game-a is still short of 16
        self.assertTrue(self.lease("light", gib=1, floor=8).startswith("GRANTED"))       # not starved for big-run
        text = "\n".join(D.slot_lines())
        self.assertNotIn("DRAINING", text)
        self.assertIn("big-run waits for 16 GiB RAM free before launch (9.0 GiB now, 11.0 if all holders left), "
                      "so nothing is held back for it", text)

    def test_the_oldest_qualifying_waiter_goes_first_and_short_waits_drain_nothing(self):
        self.lease("a", gib=6)
        self.assertTrue(self.lease("walk", count=4).startswith("NOT YET"))
        self.age("walk", minutes=30, granted=False)
        self.assertTrue(self.lease("big-run", count=4).startswith("NOT YET"))
        self.assertIn("draining game for walk", self.lease("small"))
        self.release("a")
        self.assertIn("draining game for walk", self.lease("big-run", count=4))        # walk was first
        self.assertTrue(self.lease("walk", count=4).startswith("GRANTED"))

    def test_waits_under_the_threshold_change_nothing(self):
        self.lease("a", gib=6)
        self.lease("big-run", count=4)
        self.assertTrue(self.lease("b", gib=6).startswith("GRANTED"))

    def test_config(self):
        self.assertTrue(C._valid("resources", GAME))
        self.assertFalse(C._valid("resources", dict(game=dict(slots=4, drain_after_minutes=-5))))


if __name__ == "__main__":
    unittest.main()
