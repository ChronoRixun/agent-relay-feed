# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 ChronoRixun
"""The board keeps itself true: cards that ran as jobs close, quiet working cards go back, the waits-for-owner mark
ends with news, and what runs is listed first."""
import contextlib
import io
import time
from types import SimpleNamespace
from unittest.mock import patch

import delegate as D
import feed as F
import planboard as P
from tests import test_board_review as TR

HOUR = 3600


def board():
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf), patch.object(D, "_native_records", lambda: []):
        D.cmd_board(SimpleNamespace(hours=1))
    return buf.getvalue()


class JobCardTests(TR.Base):
    def started_card(self, job, title="Update test", **st):
        self.job(job, **st)
        card = P.add(self.td, title, "supervisor")
        P.started(self.td, card["id"], job, "supervisor")
        return card["id"]

    def test_a_card_closes_when_its_job_ended_clean(self):
        cid = self.started_card("j-clean", state="done", finished=time.time() - 120)
        changed = P.settle_cards(self.td, D.card_job_end, D.run_live)
        self.assertEqual([c[0] for c in changed], [cid])
        card = P.find(P.load(self.td), cid)
        self.assertEqual((card["state"], card["job"]), ("done", "j-clean"))
        self.assertLess(card["done_at"], time.time() - 100)          # when the job ended, not now
        self.assertEqual(P.settle_cards(self.td, D.card_job_end, D.run_live), [])     # nothing left to change

    def test_a_card_waits_while_its_job_runs_or_needs_a_look_then_closes_once_reviewed(self):
        running = self.started_card("j-run")
        look = self.started_card("j-look", title="Flagged", state="done", verdict="partial")
        with patch.object(D, "runner_alive", lambda st: True):
            P.settle_cards(self.td, D.card_job_end, D.run_live)
        data = P.load(self.td)
        self.assertEqual([P.find(data, c)["state"] for c in (running, look)], ["started", "started"])
        D.set_reviewed("j-look")
        P.settle_cards(self.td, D.card_job_end, D.run_live)
        self.assertEqual(P.find(P.load(self.td), look)["state"], "done")

    def test_plan_done_closes_a_card_once_its_job_ended_never_while_it_runs(self):
        running = self.started_card("j-busy")
        with self.assertRaises(SystemExit) as e, patch.object(D, "runner_alive", lambda st: True):
            self.cli("plan", "done", running)
        self.assertIn("has not ended", str(e.exception))
        self.assertNotIn("mark the job reviewed", str(e.exception))
        ended = self.started_card("j-over", title="Over", state="done", verdict="partial")   # needs a look, not reviewed
        self.assertIn("DONE:", self.cli("plan", "done", ended, "--note", "passed"))
        card = P.find(P.load(self.td), ended)
        self.assertEqual((card["state"], card["done_note"], card["job"]), ("done", "passed", "j-over"))

    def test_a_follow_up_opens_a_closed_card_again(self):
        cid = self.started_card("j-first", state="done")
        P.settle_cards(self.td, D.card_job_end, D.run_live)
        self.assertEqual(D.carry_card("j-first", "j-second", "supervisor")["id"], cid)
        card = P.find(P.load(self.td), cid)
        self.assertEqual((card["state"], card["job"], card.get("done_at")), ("started", "j-second", None))

    def test_the_page_keeps_a_closed_cards_job_outcome_and_status(self):
        cid = self.started_card("j-shown", state="done", verdict="pass", finished=time.time())
        P.set_status(self.td, cid, "passed, nothing lost", "release-lead")
        P.settle_cards(self.td, D.card_job_end, D.run_live)
        card = next(c for c in F.plan_snapshot()["cards"] if c["id"] == cid)
        self.assertEqual((card["column"], card["job_state"], card["verdict"]), ("done", "done", "pass"))

    def test_start_ready_settles_cards(self):
        cid = self.started_card("j-ready", state="done")
        D.start_ready()
        self.assertEqual(P.find(P.load(self.td), cid)["state"], "done")


class MovedBackTests(TR.Base):
    def test_a_quiet_working_card_goes_back_and_says_so(self):
        card = P.add(self.td, "Hand work", "s", session="builder")
        P.begin(self.td, card["id"], "builder", now=time.time() - 3 * HOUR)
        changed = P.settle_cards(self.td, D.card_job_end, D.run_live)
        self.assertEqual(len(changed), 1)
        self.assertIn("no news for 3 h", changed[0][2])
        moved = P.find(P.load(self.td), card["id"])
        self.assertEqual(moved["state"], "planned")
        self.assertIn("MOVED BACK", D._card_line(P.load(self.td), moved))
        self.assertIn("MOVED BACK: Hand work (builder)", board())
        P.begin(self.td, card["id"], "builder")                 # its work goes on
        again = P.find(P.load(self.td), card["id"])
        self.assertEqual((again["state"], again.get("moved_back")), ("working", None))

    def test_news_or_a_held_slot_keeps_it_working(self):
        fresh = P.add(self.td, "Fresh", "s", session="a")
        P.begin(self.td, fresh["id"], "a", now=time.time() - 3 * HOUR)
        P.set_status(self.td, fresh["id"], "still on it", "a")
        slot = P.add(self.td, "On a slot", "s", session="b")
        P.begin(self.td, slot["id"], "b", now=time.time() - 3 * HOUR)
        self.lease("--as", "b-run", "build", "--wait", "0", "--card", slot["id"])
        self.assertEqual(P.settle_cards(self.td, D.card_job_end, D.run_live), [])
        self.release("b-run")


class WaitsForOwnerTests(TR.Base):
    def test_the_mark_keeps_its_time_and_ends_with_a_new_status(self):
        card = P.add(self.td, "Beta", "s", for_owner=True, now=1000.0)
        self.assertEqual(card["for_owner_at"], 1000.0)
        P.set_status(self.td, card["id"], "still waits for the yes", "s", for_owner=True, now=2000.0)
        kept = P.find(P.load(self.td), card["id"])
        self.assertEqual((kept["for_owner"], kept["for_owner_at"]), (True, 1000.0))
        self.assertIn("[WAITS FOR THE OWNER since", D._card_line(P.load(self.td), kept))
        P.set_status(self.td, card["id"], "yes given, publishing", "s")
        done = P.find(P.load(self.td), card["id"])
        self.assertEqual((done.get("for_owner"), done.get("for_owner_at")), (None, None))
        self.assertIn("no longer waits for the owner (new status)", [e["what"] for e in P.load(self.td)["log"]])

    def test_the_cli_status_keeps_it_with_waits_owner(self):
        card = P.add(self.td, "Beta", "s")
        self.assertIn("[WAITS FOR THE OWNER]", self.cli("plan", "status", card["id"], "built", "--waits-owner"))
        self.assertTrue(P.find(P.load(self.td), card["id"]).get("for_owner_at"))
        P.edit(self.td, card["id"], "s", for_owner=False)
        self.assertNotIn("for_owner_at", P.find(P.load(self.td), card["id"]))

    def test_a_slot_taken_for_the_card_ends_it(self):
        card = P.add(self.td, "Beta", "s", for_owner=True)
        self.lease("--as", "tester", "build", "--wait", "0", "--card", card["id"])
        self.assertIsNone(P.find(P.load(self.td), card["id"]).get("for_owner"))
        self.release("tester")


class RunningFirstTests(TR.Base):
    def test_plan_list_puts_what_runs_first_and_names_the_first_free_card(self):
        P.add(self.td, "Waiting one", "s")
        runs = P.add(self.td, "Runs on a slot", "s", session="tester")
        self.lease("--as", "tester-run", "second-pc", "--wait", "0", "--card", runs["id"])
        text = self.cli("plan")
        lines = text.splitlines()
        self.assertEqual(lines[1], "RUNNING NOW:")
        self.assertIn("Runs on a slot", lines[2])
        self.assertEqual(sum("Runs on a slot" in line for line in lines), 1)      # not again under NEXT
        self.assertIn("first free card for a relay job: #1 Waiting one", board())
        self.release("tester-run")

    def test_a_job_that_runs_is_listed_first_too(self):
        self.job("j-live")
        card = P.add(self.td, "Job card", "s")
        P.started(self.td, card["id"], "j-live", "s")
        with patch.object(D, "runner_alive", lambda st: True):
            text = self.cli("plan")
        self.assertEqual(text.splitlines()[1:3][0], "RUNNING NOW:")
        self.assertNotIn("STARTED OR DONE", text)


if __name__ == "__main__":
    import unittest
    unittest.main()
