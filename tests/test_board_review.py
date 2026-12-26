# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 ChronoRixun
"""The board review: whose answer a question waits for, work without a card, the feed's slot holders, stale words,
done results, one Next up at a time, job titles, and the Next / Later / Ideas groups."""
import contextlib
import io
import json
import sys
import time
import unittest
from unittest.mock import patch

import delegate as D
import feed as F
import mailroom
import planboard as P
from tests import test_planboard as TP


class Base(TP.Base):
    def setUp(self):
        super().setUp()
        p = patch.dict(D.CONFIG, machine_name="the main PC",
                       resources={"build": {"slots": 1}, "game": {"slots": 2}, "second-pc": {"slots": 1, "remote": "the build PC"}})
        p.start()
        self.addCleanup(p.stop)

    def lease(self, *argv):
        buf = io.StringIO()
        with patch.object(sys, "argv", ["delegate.py", "lease", *argv]), contextlib.redirect_stdout(buf):
            try:
                D.main()
            except SystemExit:
                pass
        return buf.getvalue()

    def release(self, holder, resource=None):
        with contextlib.redirect_stdout(io.StringIO()):
            D.cmd_release(D.argparse.Namespace(job=None, holder=holder, resource=resource))


class WhoseAnswerTests(Base):
    def test_a_question_says_whose_answer_it_waits_for_and_a_pause_is_calm(self):
        jd = self.job("j-owned")
        meta = json.loads((jd / "meta.json").read_text(encoding="utf-8"))
        meta.update(owner="release-lead", backend="codex")
        (jd / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
        D.journal(jd, "asked", "Which build do you want?")
        with patch.object(D, "runner_alive", lambda st: True):
            s = F.job_summary(jd, time.time())
        self.assertEqual((s["waiting_for"], s["question"]), ("release-lead", "Which build do you want?"))
        plain = self.job("j-plain")
        D.journal(plain, "phase", "paused: waiting for the build slot until 22:00")
        with patch.object(D, "runner_alive", lambda st: True):
            s = F.job_summary(plain, time.time() + 3600)        # quiet for an hour, but on purpose
        self.assertIsNone(s["waiting_for"])
        self.assertTrue(s["paused"])
        self.assertFalse(s["stalled"])
        self.assertIn('phase \\"paused: <what you wait for> until <time>\\"'.replace('\\"', '"'), D.PHASE_RULES)


class CardMemoryTests(Base):
    def test_a_named_holder_is_linked_to_its_last_open_card_and_told(self):
        card = P.add(self.td, "Save keeper", "s")
        self.lease("--as", "keeper", "build", "--wait", "0", "--card", card["id"])
        self.release("keeper")
        text = self.lease("--as", "keeper", "build", "--wait", "0")          # no --card this time
        self.assertIn(f"NOTE: linked to plan card {card['id']} (Save keeper) as last time", text)
        self.assertTrue(text.strip().splitlines()[-1].startswith("GRANTED"))
        self.assertTrue(P.auto_line(P.find(P.load(self.td), card["id"]), is_live=D.run_live).startswith("running now"))
        self.release("keeper")
        text = self.lease("--as", "keeper", "build", "--wait", "0", "--card", "none")
        self.assertNotIn("NOTE", text)
        self.release("keeper")
        self.assertNotIn("NOTE", self.lease("--as", "keeper", "build", "--wait", "0"))   # forgotten
        self.release("keeper")

    def test_a_done_card_is_not_remembered(self):
        card = P.add(self.td, "Shipped", "s")
        self.lease("--as", "shipper", "build", "--wait", "0", "--card", card["id"])
        self.release("shipper")
        P.finish(self.td, card["id"], "s", "out")
        self.assertNotIn("NOTE", self.lease("--as", "shipper", "build", "--wait", "0"))


class HolderTests(Base):
    def test_holders_of_every_slot_are_alone_and_the_feed_lists_named_holders(self):
        card = P.add(self.td, "Big game run", "s")
        self.lease("--as", "big", "game", "--count", "2", "--wait", "0", "--card", card["id"])
        self.lease("--as", "loose", "build", "--wait", "0")
        rows = {r["holder"]: r for r in D.uncarded_holds()}
        self.assertEqual(list(rows), ["loose"])
        self.assertEqual(rows["loose"]["alone"], [])                       # build has one slot: not "alone"
        self.release("big")
        self.lease("--as", "big", "game", "--count", "2", "--wait", "0", "--card", "none")
        rows = {r["holder"]: r for r in D.uncarded_holds()}
        self.assertEqual(rows["big"]["alone"], ["game"])
        self.assertIn("big (game, alone, ", D.uncarded_line())
        snap = F.snapshot(12)
        holders = {h["holder"]: h for h in snap["holders"]}
        self.assertEqual(holders["big"]["what"], [("game", 2, True)])
        self.assertIsNone(holders["loose"]["card"])


class WordsAndResultsTests(Base):
    def test_stale_words_get_a_hint_and_a_date_does_not(self):
        card = P.add(self.td, "Port", "s")
        self.assertIn('NOTE: "tonight" will be wrong tomorrow', self.cli("plan", "status", card["id"], "runs", "tonight"))
        self.assertNotIn("NOTE", self.cli("plan", "status", card["id"], "runs", "until", "12-26", "03:00"))

    def test_a_done_card_shows_its_result_not_its_old_status(self):
        a = P.add(self.td, "With a note", "s", status="check running since 23:05")
        b = P.add(self.td, "Without one", "s", status="check running since 23:05")
        P.finish(self.td, a["id"], "s", "published 1.9.16")
        P.finish(self.td, b["id"], "s")
        out = self.cli("plan")
        self.assertIn("- done: published 1.9.16", out)
        self.assertIn("- done, no result noted", out)
        self.assertNotIn("check running since 23:05", out)

    def test_plan_mine_goes_by_by_as_well(self):
        P.add(self.td, "Mine", "s", session="release-2")
        self.assertIn("release-2: 1 open card", self.cli("plan", "--by", "release-2", "mine"))

    def test_a_job_without_a_name_is_called_after_its_brief(self):
        brief = self.td / "brief.md"
        brief.write_text("\n# Port the fix to the beta\n\nDetails...", encoding="utf-8")
        self.assertEqual(D.job_title(dict(prompt_source=str(brief), cwd="/work/release-tools"), "j"), "Port the fix to the beta")
        self.assertEqual(D.job_title(dict(cwd="/work/release-tools"), "j"), "release-tools")


class MailTests(Base):
    def test_one_next_up_at_a_time_and_a_short_board_line(self):
        P.add(self.td, "Relay work", "s", agent="gpt-luna-med", brief="b.md")
        self.assertIsNotNone(D.offer_next_card())
        with P.editing(self.td) as data:
            data["cards"][0]["nudged"] = time.time() - 2 * D.PLAN_OFFER_REPEAT_S
        self.assertIsNotNone(D.offer_next_card())
        unread = mailroom.unread(self.td)
        self.assertEqual(len(unread), 1)                                     # the newer one replaced the first
        mailroom.send(self.td, "old-name", "someone", "hello", now=time.time() - 5 * 86400)
        mailroom.send(self.td, "worker", "someone", "hi")
        line = D.mail_line()
        self.assertTrue(line.startswith("MAIL: 2 unread: "), line)          # the 5-day-old one is left to `mail`
        self.assertIn("1 for supervisor (newest", line)
        self.assertNotIn("old-name", line)


class GroupTests(Base):
    def test_only_next_cards_are_offered_and_the_list_shows_the_groups(self):
        later = P.add(self.td, "Later work", "s", agent="gpt-luna-med", group="later")
        idea = P.add(self.td, "An idea", "s", group="ideas")
        now = P.add(self.td, "Now work", "s", agent="gpt-luna-med")
        self.assertEqual(P.next_card(P.load(self.td))["id"], now["id"])
        P.finish(self.td, now["id"], "s")
        self.assertIsNone(P.next_card(P.load(self.td)))                     # Later and Ideas are never offered
        out = self.cli("plan")
        self.assertLess(out.index("LATER:"), out.index("Later work"))
        self.assertLess(out.index("IDEAS:"), out.index("An idea"))
        self.cli("plan", "edit", later["id"], "--group", "next", "--waits-owner")
        card = P.find(P.load(self.td), later["id"])
        self.assertEqual((P.group(card), card.get("for_owner")), ("next", True))
        self.assertIn("[WAITS FOR THE OWNER since", self.cli("plan"))
        self.cli("plan", "edit", later["id"], "--not-waiting-owner")
        self.assertIsNone(P.find(P.load(self.td), later["id"]).get("for_owner"))
        with self.assertRaises(SystemExit):
            self.cli("plan", "edit", idea["id"], "--group", "someday")

    def test_the_page_moves_a_card_between_groups_with_the_pin(self):
        card = P.add(self.td, "Phone idea", "s")
        self.assertEqual(F.plan_post(dict(action="group", card=card["id"], group="later")), (200, dict(ok=True, group="later")))
        self.assertEqual(F.plan_post(dict(action="group", card=card["id"], group="next")), (200, dict(ok=True, group="next")))
        self.assertEqual(F.plan_post(dict(action="group", card=card["id"], group="someday"))[0], 409)
        shown = [c for c in F.plan_snapshot()["cards"] if c["id"] == card["id"]][0]
        self.assertIn("group", shown)


if __name__ == "__main__":
    unittest.main()
