# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 ChronoRixun
"""The plan board: cards, their order, the offer to the owner session, the queue page's data and changes."""
import contextlib
import io
import json
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import delegate as D
import feed as F
import mailroom
import planboard as P
from tests.helpers import temporary_directory


class Base(unittest.TestCase):
    def setUp(self):
        self._td = temporary_directory()
        self.td = Path(self._td.__enter__())
        self.addCleanup(self._td.__exit__, None, None, None)
        for p in (patch.multiple(D, DELEGATE_ROOT=self.td, JOBS_ROOT=self.td / "jobs", AGENTS_ROOT=self.td / "agents"),
                  patch.dict(D.CONFIG, resources={}, queue_max_running=3, plan_owner="supervisor", feed_pin="4821"),
                  patch.dict(F._pin_failures, clear=True)):
            p.start()
            self.addCleanup(p.stop)

    def job(self, name, state="running", **st):
        jd = self.td / "jobs" / name
        jd.mkdir(parents=True)
        (jd / "meta.json").write_text(json.dumps(dict(job_id=name, profile="gpt-luna-med", created=time.time())), encoding="utf-8")
        (jd / "status.json").write_text(json.dumps(dict(state=state, started=time.time() - 60, **st)), encoding="utf-8")
        return jd

    def cli(self, *argv):
        buf = io.StringIO()
        with patch.object(sys, "argv", ["delegate.py", *argv]), contextlib.redirect_stdout(buf):
            D.main()
        return buf.getvalue()


class CardTests(Base):
    def test_order_hold_question_and_start(self):
        a = P.add(self.td, "First", "supervisor")
        b = P.add(self.td, "Second", "supervisor", agent="gpt-luna-med", needs=["build, game"])
        c = P.add(self.td, "Urgent", "owner", at=1)
        data = P.load(self.td)
        self.assertEqual([x["title"] for x in P.waiting(data)], ["Urgent", "First", "Second"])
        self.assertEqual(P.find(data, "#3", by_place=True)["needs"], ["build", "game"])
        P.move(self.td, b["id"], 1, "owner")
        self.assertEqual([x["title"] for x in P.waiting(P.load(self.td))], ["Second", "Urgent", "First"])
        P.hold(self.td, b["id"], True, "owner")
        self.assertEqual(P.next_card(P.load(self.td))["title"], "Urgent")      # a held card is skipped
        P.ask(self.td, c["id"], "Is the build slot needed?", "supervisor")
        self.assertIsNone(P.next_card(P.load(self.td)))                         # the next card waits for its answer
        done = P.answer(self.td, c["id"], "No, go ahead", "owner")
        self.assertEqual(done["answer"]["question"], "Is the build slot needed?")
        self.assertEqual(P.next_card(P.load(self.td))["id"], c["id"])
        P.started(self.td, c["id"], "job-1", "supervisor")
        with self.assertRaises(ValueError):
            P.check_startable(self.td, c["id"])
        with self.assertRaises(ValueError):
            P.move(self.td, c["id"], 1, "owner")
        P.drop(self.td, a["id"], "owner", "not needed")
        data = P.load(self.td)
        self.assertEqual([x["title"] for x in P.waiting(data)], ["Second"])
        whats = [e["what"] for e in data["log"]]
        self.assertIn("moved from #3 to #1", whats)
        self.assertIn("dropped: not needed", whats)

    def test_text_is_cleaned_and_checked(self):
        card = P.add(self.td, "  A\x07 title\n", "x", notes="line 1\nline 2\x00")
        self.assertEqual(card["title"], "A title")
        self.assertEqual(card["notes"], "line 1\nline 2")
        long = P.add(self.td, "t", "x", status="s" * 300)
        self.assertEqual(len(long["status"]), P.STATUS_CHARS)
        self.assertEqual(P.STATUS_CHARS, 240)
        for bad in (dict(title=""), dict(title="t", agent="no spaces"), dict(title="t", needs=["a b"])):
            with self.assertRaises(ValueError):
                P.add(self.td, by="x", **bad)
        with self.assertRaises(ValueError):
            P.find(P.load(self.td), "#9", by_place=True)


class SessionCardTests(Base):
    def test_session_cards_keep_their_place_but_are_never_offered(self):
        work = P.add(self.td, "Port the module", "supervisor", session="Release 2")
        job = P.add(self.td, "Write the docs", "supervisor", agent="gpt-luna-med")
        data = P.load(self.td)
        self.assertEqual(P.place(data, P.find(data, work["id"])), 1)
        self.assertEqual(P.next_card(data)["id"], job["id"])        # the session's own card is skipped
        self.assertEqual(D.offer_next_card()["id"], job["id"])
        P.set_status(self.td, work["id"], "  waiting on the build\n", "supervisor")
        self.assertEqual(P.find(P.load(self.td), work["id"])["status"], "waiting on the build")
        P.begin(self.td, work["id"], "release-2")
        card = P.find(P.load(self.td), work["id"])
        self.assertEqual(card["state"], "working")
        self.assertEqual(P.place(P.load(self.td), card), None)      # no longer in the order
        with self.assertRaises(ValueError):
            P.begin(self.td, work["id"], "x")
        P.finish(self.td, work["id"], "release-2", "shipped in 1.4")
        card = P.find(P.load(self.td), work["id"])
        self.assertEqual((card["state"], card["done_note"]), ("done", "shipped in 1.4"))
        with self.assertRaises(ValueError):
            P.finish(self.td, work["id"], "x")
        P.started(self.td, job["id"], "job-1", "supervisor")
        with self.assertRaises(ValueError):                         # a job card follows its job
            P.finish(self.td, job["id"], "x")
        P.set_status(self.td, job["id"], "", "x")
        self.assertIsNone(P.find(P.load(self.td), job["id"])["status"])

    def test_the_commands(self):
        self.cli("plan", "--by", "supervisor", "add", "Port the module", "--session", "Release 2", "--status", "planning")
        out = self.cli("plan")
        self.assertIn("session: Release 2", out)
        self.assertIn("- planning", out)
        card = P.load(self.td)["cards"][0]["id"]
        self.assertIn("STATUS", self.cli("plan", "status", card, "needs", "the", "owner's", "go"))
        self.assertIn("WORKING", self.cli("plan", "start", card))
        self.assertIn("WORKING ON (session cards):", self.cli("plan"))
        self.assertIn("DONE", self.cli("plan", "done", card, "--note", "v1.4"))
        self.assertIn("STARTED OR DONE:", self.cli("plan"))


class PauseTests(Base):
    def test_a_working_card_is_paused_back_into_its_place(self):
        a = P.add(self.td, "First", "s", session="Release 2")
        b = P.add(self.td, "Second", "s", session="Release 2")
        P.add(self.td, "Third", "s")
        P.begin(self.td, b["id"], "s")
        out = self.cli("plan", "pause", b["id"], "stopped", "for", "the", "day;", "next:", "the", "menus")
        self.assertIn("waits again at #2 - stopped for the day; next: the menus", out)
        card = P.find(P.load(self.td), b["id"])
        self.assertEqual((card["state"], card.get("started")), ("planned", None))
        self.assertEqual(P.load(self.td)["log"][-1]["what"], "paused, waits again: stopped for the day; next: the menus")
        P.begin(self.td, b["id"], "s")
        P.pause(self.td, b["id"], "s")                              # no new status: the old one stays
        self.assertEqual(P.find(P.load(self.td), b["id"])["status"], "stopped for the day; next: the menus")
        for wrong in (a["id"], "2"):                                # not working; a number
            with self.assertRaises(SystemExit):
                self.cli("plan", "pause", wrong)

    def test_a_card_working_for_hours_without_news_is_pointed_out_then_moved_back(self):
        card = P.add(self.td, "Long one", "s", session="Release 2")
        P.begin(self.td, card["id"], "s", now=time.time() - 5 * 3600)
        self.assertGreater(P.no_news(P.find(P.load(self.td), card["id"])), 5 * 3600 - 60)
        self.assertIn("[NO NEWS FOR 5h 00m]", self.cli("plan"))
        board = io.StringIO()
        with contextlib.redirect_stdout(board):
            D.cmd_board(D.argparse.Namespace(hours=12, all=False, json=False, wide=False, owner=None))
        self.assertIn("MOVED BACK: Long one (Release 2) had no news for 2 h and waits again", board.getvalue())
        self.assertIn(f"plan start {card['id']}", board.getvalue())
        self.assertEqual(P.find(P.load(self.td), card["id"])["state"], "planned")
        P.begin(self.td, card["id"], "s")
        P.set_status(self.td, card["id"], "halfway", "s")           # news
        self.assertIsNone(P.no_news(P.find(P.load(self.td), card["id"])))
        self.assertNotIn("NO NEWS", self.cli("plan"))


class AutoLineTests(Base):
    def setUp(self):
        super().setUp()
        p = patch.dict(D.CONFIG, machine_name="the main PC", resources={"build": {"slots": 1},
                                                                     "second-pc": {"slots": 1, "remote": "the build PC"}})
        p.start()
        self.addCleanup(p.stop)

    def lease(self, *argv):
        buf = io.StringIO()
        with patch.object(sys, "argv", ["delegate.py", "lease", *argv]), contextlib.redirect_stdout(buf):
            try:
                D.main()
                code = 0
            except SystemExit as e:
                code = e.code
        return code, buf.getvalue()

    def test_a_card_shows_its_run_while_the_slot_is_held_and_its_last_run_after(self):
        card = P.add(self.td, "Port the fix", "supervisor", session="Release 2", status="written by hand")
        code, text = self.lease("--as", "port-run", "build", "--wait", "0", "--card", card["id"])
        self.assertEqual(code, 0)
        self.assertTrue(text.strip().splitlines()[-1].startswith("GRANTED"))       # still the last line
        line = P.auto_line(P.find(P.load(self.td), card["id"]), is_live=D.run_live)
        self.assertRegex(line, r"^running now on the main PC \(build\) since \d\d:\d\d$")
        self.lease("--as", "port-run", "build", "--wait", "0", "--card", card["id"])  # asking again keeps the start
        self.assertEqual(sum(1 for e in P.load(self.td)["log"] if e["what"].startswith("running on")), 1)
        with contextlib.redirect_stdout(io.StringIO()):
            D.cmd_release(D.argparse.Namespace(job=None, holder="port-run", resource="build"))
        card = P.find(P.load(self.td), card["id"])
        self.assertRegex(P.auto_line(card, is_live=D.run_live), r"^last run on the main PC \(build\) \d\d:\d\d to \d\d:\d\d$")
        self.assertEqual(card["status"], "written by hand")                        # never touched
        self.assertEqual(P.runs(card), [])

    def test_a_remote_slot_and_a_quiet_window_name_their_place(self):
        card = P.add(self.td, "Soak", "s")
        self.lease("--as", "soak", "second-pc", "--wait", "0", "--card", card["id"], "--hours", "6")
        self.assertIn("running now on the build PC (second-pc)", P.auto_line(P.find(P.load(self.td), card["id"]), is_live=D.run_live))
        timing = P.add(self.td, "Timing run", "s")
        with patch.dict(D.CONFIG["resources"]["build"], quiet=True):
            code, _ = self.lease("--as", "timing", "quiet", "--max-minutes", "30", "--wait", "0", "--card", timing["id"])
        self.assertEqual(code, 0)
        self.assertIn("running now on the main PC (quiet window)", P.auto_line(P.find(P.load(self.td), timing["id"]), is_live=D.run_live))

    def test_a_card_runs_while_any_of_its_slots_is_held(self):
        card = P.add(self.td, "Save keeper", "s", session="Release 2")
        self.lease("--as", "keeper", "second-pc", "--wait", "0", "--card", card["id"], "--hours", "4")   # the game
        for _ in range(3):                                                                               # builds
            self.lease("--as", "keeper-build", "build", "--wait", "0", "--card", card["id"])
            line = P.auto_line(P.find(P.load(self.td), card["id"]), is_live=D.run_live)
            self.assertIn("the build PC (second-pc)", line)
            self.assertIn("the main PC (build)", line)
            with contextlib.redirect_stdout(io.StringIO()):
                D.cmd_release(D.argparse.Namespace(job=None, holder="keeper-build", resource="build"))
            line = P.auto_line(P.find(P.load(self.td), card["id"]), is_live=D.run_live)
            self.assertTrue(line.startswith("running now on the build PC (second-pc) since"), line)   # still running
        whats = [e["what"] for e in P.load(self.td)["log"] if e["card"] == card["id"]]
        self.assertEqual(sum(w.startswith("running on") for w in whats), 1)       # one line, not one per build
        self.assertFalse(any(w.startswith("stopped running") for w in whats))
        with contextlib.redirect_stdout(io.StringIO()):
            D.cmd_release(D.argparse.Namespace(job=None, holder="keeper", resource=None))
        card = P.find(P.load(self.td), card["id"])
        self.assertTrue(P.auto_line(card, is_live=D.run_live).startswith("last run on the build PC (second-pc)"))
        self.assertEqual(sum(e["what"].startswith("stopped running") for e in P.load(self.td)["log"]), 1)

    def test_a_card_from_the_one_run_version_is_read_as_one_run(self):
        card = P.add(self.td, "Old card", "s")
        with P.editing(self.td) as data:
            P.find(data, card["id"])["run"] = dict(resource="build", holder="old-run", where="the main PC (build)",
                                                   since=time.time() - 60, until=time.time() + 3600)
        self.assertEqual([r["holder"] for r in P.runs(P.find(P.load(self.td), card["id"]))], ["old-run"])
        self.assertEqual(P.settle_runs(self.td, D.run_live), 1)        # that slot is not held here: it ended
        card = P.find(P.load(self.td), card["id"])
        self.assertNotIn("run", card)
        self.assertEqual(card["last_run"]["holder"], "old-run")

    def test_a_waiting_card_with_a_held_slot_shows_under_running_and_keeps_its_place(self):
        P.add(self.td, "First", "s")
        card = P.add(self.td, "Second", "s", session="Release 2")
        self.lease("--as", "second", "build", "--wait", "0", "--card", card["id"])
        shown = [c for c in F.plan_snapshot()["cards"] if c["id"] == card["id"]][0]
        self.assertEqual((shown["column"], shown["place"], shown["state"]), ("running", 2, "planned"))
        with contextlib.redirect_stdout(io.StringIO()):
            D.cmd_release(D.argparse.Namespace(job=None, holder="second", resource="build"))
        shown = [c for c in F.plan_snapshot()["cards"] if c["id"] == card["id"]][0]
        self.assertEqual((shown["column"], shown["place"]), ("planned", 2))

    def test_slots_held_without_a_card_are_listed(self):
        card = P.add(self.td, "Carded", "s")
        self.lease("--as", "with-card", "build", "--wait", "0", "--card", card["id"])
        self.lease("--as", "evening-run", "second-pc", "--wait", "0", "--hours", "4")
        rows = D.uncarded_holds()
        self.assertEqual([(r["holder"], r["what"]) for r in rows], [("evening-run", ["second-pc"])])
        self.assertRegex(D.uncarded_line(), r"^RUNNING WITHOUT A CARD: evening-run \(second-pc, \d+m\)$")
        self.assertEqual([u["holder"] for u in F.plan_snapshot()["uncarded"]], ["evening-run"])
        self.assertIn("RUNNING WITHOUT A CARD: evening-run", self.cli("slots"))

    def test_a_bad_card_never_costs_the_slot(self):
        code, text = self.lease("--as", "x", "build", "--wait", "0", "--card", "c-20990101-000000-ffff")
        self.assertEqual(code, 0)
        lines = text.strip().splitlines()
        self.assertTrue(lines[-1].startswith("GRANTED"))
        self.assertIn("NOTE: the slot is yours, but plan card c-20990101-000000-ffff was not marked", text)

    def test_a_hold_that_ran_out_is_settled_when_it_ended(self):
        card = P.add(self.td, "Long build", "s", session="Release 2")
        P.begin(self.td, card["id"], "s", now=time.time() - 5 * 3600)
        self.lease("--as", "long", "build", "--wait", "0", "--card", card["id"])
        self.assertIsNone(P.no_news(P.find(P.load(self.td), card["id"]), is_live=D.run_live))   # held: news enough
        state = json.loads((self.td / "leases.json").read_text(encoding="utf-8"))
        for e in state["build"]:
            e["t"] -= 4 * 3600                      # it was taken 4 hours ago and ran out an hour ago (3-hour hold)
        (self.td / "leases.json").write_text(json.dumps(state), encoding="utf-8")
        with P.editing(self.td) as data:                 # the card recorded that same grant
            for run in P.find(data, card["id"])["runs"]:
                run.update(since=run["since"] - 4 * 3600, until=run["until"] - 4 * 3600)
        self.assertEqual(P.settle_runs(self.td, D.run_live), 1)
        card = P.find(P.load(self.td), card["id"])
        self.assertAlmostEqual(card["last_run"]["until"], time.time() - 3600, delta=120)
        self.assertIsNone(P.no_news(card, is_live=D.run_live))      # the run ended an hour ago: news within 2 hours
        self.assertEqual(P.settle_runs(self.td, D.run_live), 0)       # nothing more to do, nothing rewritten

    def test_no_news_after_two_hours_and_the_page_reads_without_writing(self):
        card = P.add(self.td, "Quiet one", "s", session="Release 2")
        P.begin(self.td, card["id"], "s", now=time.time() - 2.5 * 3600)
        self.assertIsNotNone(P.no_news(P.find(P.load(self.td), card["id"])))
        self.lease("--as", "q", "build", "--wait", "0", "--card", card["id"])
        before = (self.td / "plan.json").stat().st_mtime_ns
        snap = F.plan_snapshot()
        shown = [c for c in snap["cards"] if c["id"] == card["id"]][0]
        self.assertTrue(shown["auto"].startswith("running now on the main PC (build)"))
        self.assertIsNone(shown["no_news"])
        self.assertEqual((self.td / "plan.json").stat().st_mtime_ns, before)

    def test_plan_mine_lists_a_sessions_open_cards_longest_untouched_first(self):
        old = P.add(self.td, "Old one", "s", session="Release 2", now=time.time() - 9 * 3600)
        P.add(self.td, "New one", "s", session="Release 2")
        P.add(self.td, "Someone else's", "s", session="Other")
        P.finish(self.td, P.add(self.td, "Finished", "s", session="Release 2")["id"], "s")
        out = self.cli("plan", "mine", "--session", "Release 2")
        self.assertIn("Release 2: 2 open cards", out)
        self.assertLess(out.index("Old one"), out.index("New one"))
        self.assertNotIn("Someone else", out)
        self.assertNotIn("Finished", out)
        self.assertIn(old["id"], out)


class NumberTests(Base):
    def test_a_command_that_changes_a_card_refuses_its_number(self):
        P.add(self.td, "First", "s")
        second = P.add(self.td, "Second", "s")
        for argv in (["move", "2", "--to", "1"], ["hold", "#2"], ["edit", "2", "--title", "x"], ["ask", "2", "why"],
                     ["answer", "2", "x"], ["status", "2", "x"], ["start", "2"], ["pause", "2"], ["done", "2"], ["unlink", "2"],
                     ["drop", "2"]):
            with self.assertRaises(SystemExit) as refused:
                self.cli("plan", *argv)
            self.assertIn(f"#2 is now {second['id']} (Second)", str(refused.exception), argv)
        self.assertEqual([(c["title"], c["state"]) for c in P.load(self.td)["cards"]], [("First", "planned"), ("Second", "planned")])
        self.assertEqual([e["what"] for e in P.load(self.td)["log"]], ["added at #1", "added at #2"])
        self.assertIn(second["id"], self.cli("plan", "show", "#2"))

    def test_a_wrong_link_is_undone_without_touching_the_job(self):
        P.add(self.td, "First", "s")
        wrong = P.add(self.td, "Second", "s")
        P.add(self.td, "Third", "s")
        jd = self.job("j-1", state="done", finished=time.time(), verdict="pass")
        before = {f.name: f.read_bytes() for f in jd.iterdir()}
        P.started(self.td, wrong["id"], "j-1", "s")
        for action in ("drop",):                # says how to get out of a wrong link (done closes it: its job ended)
            with self.assertRaises(SystemExit) as refused:
                self.cli("plan", action, wrong["id"])
            self.assertIn(f"plan unlink {wrong['id']}", str(refused.exception))
        out = self.cli("plan", "unlink", wrong["id"], "--why", "that job was for another card")
        self.assertIn("waits again at #2. j-1 is untouched.", out)
        card = P.find(P.load(self.td), wrong["id"])
        self.assertEqual((card["state"], card.get("job"), card.get("started")), ("planned", None, None))
        self.assertEqual({f.name: f.read_bytes() for f in jd.iterdir()}, before)
        self.assertEqual(P.load(self.td)["log"][-1]["what"], "unlinked from j-1: that job was for another card")
        with self.assertRaises(SystemExit):     # nothing left to unlink
            self.cli("plan", "unlink", wrong["id"])
        self.assertIn("DROPPED", self.cli("plan", "drop", wrong["id"]))


class OfferTests(Base):
    def setUp(self):
        super().setUp()
        self.card = P.add(self.td, "Port the fix", "supervisor", agent="gpt-luna-med", brief="briefs/fix.md", needs=["build"])

    def offer(self):
        return D.offer_next_card()

    def test_offered_once_to_the_owner_with_the_command_to_start_it(self):
        self.assertEqual(self.offer()["id"], self.card["id"])
        mail = mailroom.unread(self.td)
        self.assertEqual([(m["to"], m["from"]) for m in mail], [("supervisor", "planboard")])
        self.assertIn(f'--prompt-file "briefs/fix.md" --card {self.card["id"]}', mail[0]["text"])
        self.assertIn("plan ask", mail[0]["text"])
        self.assertIsNone(self.offer())                         # not again for a while
        with patch.object(time, "time", lambda: P.load(self.td)["cards"][0]["nudged"] + D.PLAN_OFFER_REPEAT_S + 1):
            self.assertIsNotNone(self.offer())

    def test_not_offered_while_something_else_has_the_way(self):
        with patch.dict(D.CONFIG, queue_max_running=1):
            self.job("j-run")
            with patch.object(D, "runner_alive", lambda st: True):
                self.assertIsNone(self.offer())                 # every relay slot taken
        self.job("j-q", state="queued")
        self.assertIsNone(self.offer())                         # a bridge-queued job goes first
        (self.td / "jobs" / "j-q" / "status.json").write_text(json.dumps(dict(state="done")), encoding="utf-8")
        with patch.object(D, "quiet_rows", lambda now=None: [dict(granted=True, holder="t")]):
            self.assertIsNone(self.offer())
        with patch.dict(D.CONFIG, resources={"build": {"slots": 1}}), \
                patch.object(D.leases, "snapshot", lambda *a, **k: [dict(name="build", slots=1, held=[dict(slot=0)])]):
            self.assertIsNone(self.offer())                     # the slot it needs is taken
        self.assertIsNotNone(self.offer())

    def test_start_ready_offers_it(self):
        D.start_ready()
        self.assertEqual(len(mailroom.unread(self.td)), 1)


class CommandTests(Base):
    def test_the_plan_commands(self):
        out = self.cli("plan", "--by", "supervisor", "add", "Write the docs", "--agent", "gpt-luna-med", "--needs", "build",
                       "--link", "docs/design.md", "--notes", "agreed on Monday")
        self.assertIn("ADDED", out)
        self.cli("plan", "add", "Hotfix", "--at", "1")
        self.assertIn("#2  ", self.cli("plan"))
        hotfix, docs = [c["id"] for c in P.waiting(P.load(self.td))]
        self.assertIn("MOVED", self.cli("plan", "move", docs, "--to", "1"))
        self.assertIn("HELD", self.cli("plan", "hold", hotfix))
        self.cli("plan", "--by", "supervisor", "ask", docs, "Start", "this", "now?")
        board = io.StringIO()
        with contextlib.redirect_stdout(board):
            D.cmd_board(D.argparse.Namespace(hours=12, all=False, json=False, wide=False, owner=None))
        self.assertIn("QUESTION on #1 Write the docs from supervisor: Start this now?", board.getvalue())
        self.assertIn("ANSWERED", self.cli("plan", "answer", docs, "yes"))
        self.assertIn("yes", mailroom.unread(self.td)[-1]["text"])
        show = self.cli("plan", "show", "1")
        self.assertIn("| agreed on Monday", show)
        self.assertIn("link: docs/design.md", show)
        with self.assertRaises(SystemExit):
            self.cli("plan", "add", "x", "--agent", "no-such-agent")


class RunCardTests(Base):
    def test_run_card_starts_the_card_and_names_the_job(self):
        card = P.add(self.td, "Write the docs", "supervisor")
        (self.td / "brief.md").write_text("Do it.", encoding="utf-8")
        args = dict(profile="nous-deepseek-flash", prompt_file=str(self.td / "brief.md"), cwd=str(self.td), name=None,
                    mode="write", preamble=[], effort=None, add_dir=[], agy_mode=None, resume=None, after=None,
                    after_ok=False, wait=0, max_minutes=5, approved=None, max_usd=None, mcp=None,
                    ignore_quiet=False, owner=None, card=card["id"])
        from types import SimpleNamespace
        with patch.multiple(D, spawn_runner=lambda jd, meta: None, wait_for=lambda jd, wait: None), \
                patch.object(D.nous, "read_key", lambda cfg: "k"), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit) as refused:      # a number may be another card by now
                D.cmd_run(SimpleNamespace(**dict(args, card="#1")))
            self.assertIn(card["id"], str(refused.exception))
            self.assertFalse((self.td / "jobs").exists())       # refused before a job is made
            D.cmd_run(SimpleNamespace(**args))
            jd = sorted((self.td / "jobs").iterdir())[-1]
            meta = json.loads((jd / "meta.json").read_text(encoding="utf-8"))
            self.assertEqual((meta["card"], meta["name"]), (card["id"], "Write the docs"))
            started = P.find(P.load(self.td), card["id"])
            self.assertEqual((started["state"], started["job"]), ("started", jd.name))
            with self.assertRaises(SystemExit):     # a card starts once
                D.cmd_run(SimpleNamespace(**dict(args, card=card["id"])))


class FollowUpTests(Base):
    def test_a_follow_up_takes_over_the_card_and_keeps_the_name(self):
        card = P.add(self.td, "Minimize while a game runs", "supervisor")
        (self.td / "brief.md").write_text("Do it.", encoding="utf-8")
        args = dict(profile="nous-deepseek-flash", prompt_file=str(self.td / "brief.md"), cwd=str(self.td), name=None,
                    mode="write", preamble=[], effort=None, add_dir=[], agy_mode=None, resume=None, after=None,
                    after_ok=False, wait=0, max_minutes=5, approved=None, max_usd=None, mcp=None,
                    ignore_quiet=False, owner=None, card=card["id"])
        from types import SimpleNamespace
        out = io.StringIO()
        with patch.multiple(D, spawn_runner=lambda jd, meta: None, wait_for=lambda jd, wait: None), \
                patch.object(D.nous, "read_key", lambda cfg: "k"), contextlib.redirect_stdout(out):
            D.cmd_run(SimpleNamespace(**args))
            first = sorted((self.td / "jobs").iterdir())[-1]
            (first / "status.json").write_text(json.dumps(dict(state="done", session_id="s", finished=1, verdict="partial")),
                                               encoding="utf-8")
            time.sleep(1.1)
            D.cmd_run(SimpleNamespace(**dict(args, card=None, resume=first.name)))
            second = sorted((self.td / "jobs").iterdir())[-1]
        meta = json.loads((second / "meta.json").read_text(encoding="utf-8"))
        self.assertEqual((meta["name"], meta["card"]), ("Minimize while a game runs", card["id"]))
        self.assertEqual(P.find(P.load(self.td), card["id"])["job"], second.name)
        self.assertIn("(follows this follow-up)", out.getvalue())
        self.assertEqual(P.load(self.td)["log"][-1]["what"], f"follows {second.name}, which continues {first.name}")
        self.assertIsNone(D.carry_card("no-such-job", "x", "s"))      # a job no card follows: nothing changes

    def test_the_automatic_resume_carries_the_card(self):
        card = P.add(self.td, "Long port", "supervisor")
        P.started(self.td, card["id"], "old-job", "s")
        self.assertEqual(P.follow(self.td, "old-job", "new-job", "auto-resume")["job"], "new-job")
        self.assertIsNone(P.follow(self.td, "old-job", "newer-job", "auto-resume"))    # it already moved on


class PageTests(Base):
    def setUp(self):
        super().setUp()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), F.Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def post(self, **body):
        req = urllib.request.Request(f"http://127.0.0.1:{self.server.server_port}/api/plan", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read())

    def get(self, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.server.server_port}{path}", timeout=10) as r:
            return r.read().decode("utf-8")

    def test_columns_follow_the_jobs(self):
        with patch.object(D, "runner_alive", lambda st: True):
            for title, job, state, extra in (("Running one", "j-1", "running", {}),
                                             ("Failed one", "j-2", "failed", dict(finished=time.time())),
                                             ("Good one", "j-3", "done", dict(finished=time.time(), verdict="pass"))):
                card = P.add(self.td, title, "s")
                self.job(job, state=state, **extra)
                P.started(self.td, card["id"], job, "s")
            gone = P.add(self.td, "Pruned one", "s")
            P.started(self.td, gone["id"], "j-gone", "s")
            P.add(self.td, "Waiting one", "s")
            P.begin(self.td, P.add(self.td, "Session one", "s", session="Release 2")["id"], "s")
            P.finish(self.td, P.add(self.td, "Finished one", "s", session="Release 2")["id"], "s")
            dropped = P.add(self.td, "Dropped one", "s")
            P.drop(self.td, dropped["id"], "s")
            snap = json.loads(self.get("/api/plan"))
        cols = {c["title"]: c["column"] for c in snap["cards"]}
        self.assertEqual(cols, {"Running one": "running", "Failed one": "look", "Good one": "done",
                                "Pruned one": "done", "Waiting one": "planned", "Session one": "running",
                                "Finished one": "done"})
        self.assertEqual(snap["next"], [c for c in snap["cards"] if c["title"] == "Waiting one"][0]["id"])
        done = sorted((c for c in snap["cards"] if c["column"] == "done"), key=lambda c: -c["ended"])
        self.assertEqual(done[0]["title"], "Finished one")      # finished last, so shown first
        self.assertTrue(all(c["ended"] for c in snap["cards"]))
        self.assertTrue(snap["can_edit"])
        self.assertIn("Plan board", self.get("/queue"))

    def test_changes_need_the_pin_and_a_real_card(self):
        a = P.add(self.td, "A", "s")
        b = P.add(self.td, "B", "s")
        self.assertEqual(self.post(pin="0000", action="move", card=b["id"], to=1)[0], 401)
        self.assertEqual(self.post(pin="4821", action="move", card=b["id"], to=1), (200, dict(ok=True, place=1)))
        self.assertEqual(P.waiting(P.load(self.td))[0]["id"], b["id"])
        self.assertEqual(P.load(self.td)["log"][-1]["by"], "owner")
        self.assertEqual(self.post(pin="4821", action="move", card="../x", to=1)[0], 404)
        self.assertEqual(self.post(pin="4821", action="move", card=a["id"], to="1")[0], 400)
        self.assertEqual(self.post(pin="4821", action="hold", card=a["id"], on=True)[1]["state"], "held")
        self.assertEqual(self.post(pin="4821", action="answer", card=a["id"], text="x")[0], 409)   # no question
        P.ask(self.td, a["id"], "Now?", "supervisor")
        self.assertEqual(self.post(pin="4821", action="answer", card=a["id"], text="Yes")[0], 200)
        self.assertEqual(mailroom.unread(self.td)[-1]["to"], "supervisor")
        code, body = self.post(pin="4821", action="add", title="From the phone", notes="idea")
        self.assertEqual(code, 200)
        self.assertEqual(P.find(P.load(self.td), body["card"])["added_by"], "owner")
        self.assertEqual(self.post(pin="4821", action="status", card=a["id"], text="waiting on art")[1]["status"],
                         "waiting on art")
        P.begin(self.td, b["id"], "s", now=time.time() - 4 * 3600)
        self.assertGreater([c for c in json.loads(self.get("/api/plan"))["cards"] if c["id"] == b["id"]][0]["no_news"], 0)
        self.assertEqual(self.post(pin="4821", action="pause", card=b["id"])[0], 200)
        self.assertEqual(P.find(P.load(self.td), b["id"])["state"], "planned")
        self.assertEqual(self.post(pin="4821", action="pause", card=b["id"])[0], 409)     # not working now
        self.assertEqual(self.post(pin="4821", action="done", card=a["id"])[0], 200)
        self.assertEqual(P.find(P.load(self.td), a["id"])["state"], "done")
        self.assertEqual(self.post(pin="4821", action="done", card=a["id"])[0], 409)
        self.assertEqual(self.post(pin="4821", action="launch", card=a["id"])[0], 404)
        with patch.dict(D.CONFIG, feed_pin=""):
            self.assertEqual(self.post(pin="4821", action="hold", card=a["id"], on=False)[0], 403)

    def test_the_demo_shows_invented_cards_and_changes_nothing(self):
        P.add(self.td, "Real card", "s")
        with patch.object(F.Handler, "demo", True):
            snap = json.loads(self.get("/api/plan"))
            self.assertNotIn("Real card", [c["title"] for c in snap["cards"]])
            self.assertEqual(self.post(pin="4821", action="add", title="x")[0], 403)
        self.assertEqual(len(P.load(self.td)["cards"]), 1)


if __name__ == "__main__":
    unittest.main()
