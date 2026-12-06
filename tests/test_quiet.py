# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 ChronoRixun
"""Quiet windows: every slot of several resources at once, for a fixed time."""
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
import leases as L
from tests.helpers import temporary_directory
from tests.test_messaging import codex_command
from tests.test_phase import make_job

RESOURCES = {
    'build': {'slots': 2, 'rule': 'compiling', 'quiet': True},
    'game': {'slots': 4, 'rule': 'running the game', 'quiet': True},
    'desktop': {'slots': 1, 'rule': 'the visible desktop'},
}
KINDS = ['build', 'game']


class QuietStateTests(unittest.TestCase):
    def setUp(self):
        self._td = temporary_directory()
        self.td = self._td.__enter__()
        self.addCleanup(self._td.__exit__, None, None, None)

    def quiet(self, holder='timing', minutes=30, now=1000, **kw):
        return L.quiet_acquire(self.td, RESOURCES, holder, kw.pop('kinds', KINDS), minutes, now=now, **kw)

    def test_granted_at_once_when_everything_is_free(self):
        got = self.quiet()
        self.assertTrue(got['ok'], got)
        self.assertEqual(got['until'], 1000 + 30 * 60)
        self.assertEqual([e['slot'] for e in L.holding(self.td, 'game', 'timing', now=1001)], [1, 2, 3, 4])
        self.assertEqual(len(L.holding(self.td, 'build', 'timing', now=1001)), 2)
        self.assertEqual(L.holding(self.td, 'desktop', 'timing', now=1001), [])       # not one of its kinds
        refused = L.acquire(self.td, RESOURCES, 'game', 'job-b', now=1002)
        self.assertFalse(refused['ok'])
        self.assertIn('quiet window is held by timing for 30 more minutes', refused['reason'])
        self.assertTrue(L.acquire(self.td, RESOURCES, 'desktop', 'job-b', now=1002)['ok'])
        # asking again keeps the same window: the time limit is not extended
        self.assertEqual(self.quiet(now=1500)['until'], 1000 + 30 * 60)

    def test_nothing_is_taken_until_every_kind_is_free_and_new_leases_queue_behind_it(self):
        L.acquire(self.td, RESOURCES, 'build', 'job-a', now=900)
        got = self.quiet()
        self.assertFalse(got['ok'])
        self.assertEqual(got['waiting_on'], {'build': ['job-a']})
        self.assertIn('waiting for build: job-a', got['reason'])
        self.assertEqual(L.holding(self.td, 'game', 'timing', now=1001), [])           # no partial hold
        # a newcomer is held back, even on a kind with free slots...
        refused = L.acquire(self.td, RESOURCES, 'game', 'job-b', now=1001)
        self.assertFalse(refused['ok'])
        self.assertIn('quiet window for timing is queued', refused['reason'])
        # ...but a holder that already has a slot of one of its kinds may take more (no deadlock)
        self.assertTrue(L.acquire(self.td, RESOURCES, 'game', 'job-a', now=1001)['ok'])
        L.release(self.td, 'job-a')
        self.assertTrue(self.quiet(now=1010)['ok'])

    def test_a_queued_request_lapses_when_its_holder_stops_asking(self):
        L.acquire(self.td, RESOURCES, 'build', 'job-a', now=900)
        self.assertFalse(self.quiet(now=1000)['ok'])
        self.assertFalse(L.acquire(self.td, RESOURCES, 'game', 'job-b', now=1000 + 60)['ok'])
        later = 1000 + L.WAITING_FRESH_S + 1
        self.assertTrue(L.acquire(self.td, RESOURCES, 'game', 'job-b', now=later)['ok'])
        self.assertEqual(L.quiet_snapshot(self.td, now=later), [])

    def test_the_window_ends_by_itself(self):
        self.assertTrue(self.quiet(minutes=10)['ok'])
        end = 1000 + 10 * 60
        self.assertFalse(L.acquire(self.td, RESOURCES, 'build', 'job-b', now=end - 1)['ok'])
        self.assertTrue(L.acquire(self.td, RESOURCES, 'build', 'job-b', now=end)['ok'])
        self.assertIsNone(L.quiet_held(self.td, 'timing', now=end))

    def test_a_named_holder_window_also_ends_for_older_bridge_code(self):
        self.assertTrue(self.quiet(minutes=10, job=False)['ok'])
        state = json.loads((Path(self.td) / L.STATE).read_text())
        for e in state['game']:
            self.assertEqual(e['t'] + e['ttl'], 1000 + 10 * 60)       # what older code checks

    def test_release_gives_back_the_window_and_its_slots_only(self):
        L.acquire(self.td, RESOURCES, 'desktop', 'timing', now=990)
        self.assertTrue(self.quiet()['ok'])
        freed = L.release(self.td, 'timing', L.QUIET)
        self.assertEqual(sorted(freed), ['build', 'game', 'quiet'])
        self.assertIsNotNone(L.held(self.td, 'desktop', 'timing', now=1001))            # not part of the window
        self.assertTrue(L.acquire(self.td, RESOURCES, 'game', 'job-b', now=1001)['ok'])

    def test_a_job_that_ends_loses_its_window_and_its_queued_request(self):
        self.assertTrue(self.quiet(holder='job-q')['ok'])
        alive = lambda job: job != 'job-q'
        self.assertTrue(L.acquire(self.td, RESOURCES, 'game', 'job-b', is_job_alive=alive, now=1001)['ok'])
        L.release(self.td, 'job-b')
        L.acquire(self.td, RESOURCES, 'build', 'job-a', is_job_alive=alive, now=1002)
        self.assertFalse(self.quiet(holder='job-r', is_job_alive=alive, now=1003)['ok'])
        self.assertFalse(L.acquire(self.td, RESOURCES, 'game', 'job-c', is_job_alive=alive, now=1003)['ok'])
        L.release(self.td, 'job-r')                     # a job's slots are all given back when it ends
        self.assertTrue(L.acquire(self.td, RESOURCES, 'game', 'job-c', is_job_alive=alive, now=1004)['ok'])

    def test_two_windows_are_granted_in_order(self):
        L.acquire(self.td, RESOURCES, 'build', 'job-a', now=900)
        self.assertFalse(self.quiet(holder='first', now=1000)['ok'])
        second = self.quiet(holder='second', now=1001)
        self.assertFalse(second['ok'])
        self.assertEqual(second['ahead'], ['first'])
        L.release(self.td, 'job-a')
        self.assertFalse(self.quiet(holder='second', now=1002)['ok'])     # still behind the first
        self.assertTrue(self.quiet(holder='first', now=1003)['ok'])
        self.assertIn('quiet window is held by first', self.quiet(holder='second', now=1004)['reason'])

    def test_bad_requests(self):
        self.assertTrue(self.quiet(kinds=['gpu'])['unknown'])
        self.assertTrue(self.quiet(kinds=[])['unknown'])
        self.assertIn('--max-minutes', self.quiet(minutes=0)['reason'])
        self.assertIn('--max-minutes', self.quiet(minutes=L.QUIET_MAX_MINUTES + 1)['reason'])

    def test_owner_programs_keep_it_waiting(self):
        got = self.quiet(blocked=lambda: ['TheGame.exe (the owner)'])
        self.assertFalse(got['ok'])
        self.assertIn('TheGame.exe', got['reason'])

    def test_config(self):
        self.assertTrue(C._valid('resources', RESOURCES))
        self.assertFalse(C._valid('resources', {'quiet': {'slots': 1}}))
        self.assertFalse(C._valid('resources', {'build': {'slots': 1, 'quiet': 'yes'}}))
        self.assertTrue(C._valid('compiler_processes', ['cc1plus']))
        t = 'python "D:/x/delegate.py" lease --job j-1 quiet --max-minutes 45 --kinds build,game'
        self.assertEqual(C.worker_command(t), ('lease', 'quiet'))
        self.assertEqual(C.lease_options(t), dict(minutes=45, kinds=['build', 'game']))
        self.assertEqual(C.worker_command('python delegate.py lease --max-minutes 45 --job j quiet'), ('lease', 'quiet'))


class QuietCommandTests(unittest.TestCase):
    def setUp(self):
        self._td = temporary_directory()
        self.td = self._td.__enter__()
        self.addCleanup(self._td.__exit__, None, None, None)
        self.processes = []
        for p in (patch.multiple(D, JOBS_ROOT=Path(self.td) / 'jobs', AGENTS_ROOT=Path(self.td) / 'agents',
                                 DELEGATE_ROOT=Path(self.td), runner_alive=lambda st: True, ASK_POLL_S=0.05,
                                 owner_programs=lambda names: []),
                  patch.dict(D._owner_programs, at=time.time() + 3600, list=self.processes),
                  # CPU samples of the synthetic process ids: none unless a test supplies them (all count)
                  patch.object(D, 'cpu_seconds', lambda pids: {}), patch.object(D, 'CPU_SAMPLE_S', 0),
                  patch.dict(D.CONFIG, resources=RESOURCES)):
            p.start()
            self.addCleanup(p.stop)

    def call(self, fn, **kw):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            fn(SimpleNamespace(**kw))
        return out.getvalue()

    def lease(self, **kw):
        base = dict(job=None, holder='timing', wait=0, count=1, max_minutes=30, kinds=None, resource='quiet')
        base.update(kw)
        return self.call(D.cmd_lease, **base)

    def test_lease_and_release_quiet(self):
        self.assertIn('needs --max-minutes', self.lease(max_minutes=None))
        granted = self.lease()
        self.assertIn('GRANTED: quiet window until', granted)
        self.assertIn('every slot of build, game is yours', granted)
        self.assertIn('NOT YET: a quiet window is held by timing',
                      self.call(D.cmd_lease, job=None, holder='other', wait=0, count=1, resource='build'))
        self.assertIn('RELEASED', self.call(D.cmd_release, job=None, holder='timing', resource='quiet'))
        self.assertIn('GRANTED: build slot 1', self.call(D.cmd_lease, job=None, holder='other', wait=0, count=1,
                                                         resource='build'))

    def test_kinds_flag_and_unknown_kinds(self):
        self.assertIn('every slot of desktop is yours', self.lease(kinds='desktop'))
        self.assertIn('NOT GRANTED: there is no resource named gpu', self.lease(holder='t2', kinds='gpu'))

    def test_the_board_says_what_a_queued_window_waits_on(self):
        jd, _ = make_job(self.td, 'job-a')
        D.journal(jd, 'phase', 'compiling the engine')
        D.take_slot('build', 'job-a')
        self.assertIn('NOT YET: quiet window queued; waiting for build: job-a', self.lease())
        self.call(D.cmd_lease, job=None, holder='late', wait=0, count=1, resource='game')
        out = self.call(D.cmd_slots)
        self.assertIn('QUIET: queued for timing (build, game, 30 min)', out)
        self.assertIn('waiting on build: job-a, compiling the engine', out)
        self.assertIn('WAITING: late', out)
        self.assertIn('(behind the quiet window for timing)', out)
        D.free_slots('job-a')
        self.lease()
        self.assertIn('QUIET: held by timing (build, game), 30 min left', self.call(D.cmd_slots))

    def test_background_commands_are_told(self):
        self.lease()
        with patch.object(D, 'spawn_runner'):
            out = self.call(D.cmd_bg, command=['python', '-c', 'pass'], shell=False, cwd=self.td, lease=None,
                            max_minutes=5, name=None, wait=0)
        self.assertIn('QUIET: held by timing (build, game), 30 min left: do not start CPU-heavy work', out)

    def test_unleased_warning_only_without_a_build_lease(self):
        self.processes += [['1', 'cc1plus.exe', ''], ['2', 'cc1plus.exe', ''], ['3', 'ninja.exe', ''], ['4', 'python.exe', '']]
        self.assertEqual(D.unleased_warning(), '  WARN: compilers running while nobody holds build: cc1plus x2, ninja x1')
        self.assertIn('WARN: compilers running', self.call(D.cmd_slots))
        D.take_slot('build', 'someone', job=False)
        self.assertIsNone(D.unleased_warning())
        with patch.dict(D.CONFIG, resources={'game': RESOURCES['game']}):
            self.assertIsNone(D.unleased_warning())          # no build resource: nothing to compare with

    def test_watched_programs_without_a_lease_are_flagged(self):
        watched = dict(RESOURCES, game=dict(RESOURCES['game'], watch=['probe-tool', 'local-server.exe']))
        self.processes += [['1', 'probe-tool.exe', ''], ['2', 'Local-Server.exe', ''], ['3', 'cc1plus.exe', '']]
        with patch.dict(D.CONFIG, resources=watched):
            self.assertEqual(D.unleased_warning().splitlines(), [
                '  WARN: compilers running while nobody holds build: cc1plus x1',
                '  WARN: programs running while nobody holds game: local-server x1, probe-tool x1'])
            D.take_slot('game', 'job-g')
            self.assertEqual(D.unleased_warning(), '  WARN: compilers running while nobody holds build: cc1plus x1')
        self.assertTrue(C._valid('resources', watched))
        self.assertFalse(C._valid('resources', {'game': {'slots': 1, 'watch': 'probe-tool'}}))

    def test_a_folder_in_a_watch_entry_narrows_a_generic_name(self):
        watched = dict(RESOURCES, game=dict(RESOURCES['game'], watch=['runtime/app.exe', 'runtime\\App-Online']))
        self.processes += [['1', 'app.exe', 'C:\\Games\\Show\\Runtime\\app.exe'],
                           ['2', 'app.exe', 'C:\\Tools\\other\\app.exe'],
                           ['3', 'app-online.exe', 'D:/install/runtime/bin/app-online.exe'],
                           ['4', 'app.exe', 'C:\\myruntime\\app.exe'],
                           ['5', 'app.exe', None]]
        with patch.dict(D.CONFIG, resources=watched):
            self.assertEqual(D.unleased_warning(),
                             '  WARN: programs running while nobody holds game: app x1, app-online x1')

    def test_idle_compilers_do_not_count(self):
        self.processes += [['10', 'msbuild.exe', ''], ['11', 'MSBuild.exe', ''], ['12', 'cc1plus.exe', '']]
        samples = iter([{'10': 5.0, '11': 7.0, '12': 1.0}, {'10': 5.0, '11': 7.0, '12': 1.4}])
        with patch.object(D, 'cpu_seconds', lambda pids: next(samples)):
            self.assertEqual(D.busy_only(['10', '11', '12']), ['12'])
        samples = iter([{'10': 5.0, '11': 7.0, '12': 1.0}, {'10': 5.0, '11': 7.0, '12': 1.0}])
        with patch.object(D, 'cpu_seconds', lambda pids: next(samples)):
            self.assertIsNone(D.unleased_warning())                 # every compiler is idle
        # CPU time unreadable: every compiler counts, as before
        with patch.object(D, 'cpu_seconds', lambda pids: {}):
            self.assertEqual(D.unleased_warning(), '  WARN: compilers running while nobody holds build: cc1plus x1, msbuild x2')
        # a build `watch` entry (a link tool) counts whether or not it is busy
        link_tool = dict(RESOURCES, build=dict(RESOURCES['build'], watch=['link-tool']))
        self.processes.append(['13', 'link-tool.exe', ''])
        with patch.dict(D.CONFIG, resources=link_tool), patch.object(D, 'busy_only', lambda pids, wait=0: []):
            self.assertEqual(D.unleased_warning(), '  WARN: programs running while nobody holds build: link-tool x1')

    def test_prompt_mentions_quiet_only_when_configured(self):
        self.assertIn('lease --job job-7 quiet --max-minutes M', D.resource_rules('job-7'))
        with patch.dict(D.CONFIG, resources={'desktop': RESOURCES['desktop']}):
            self.assertNotIn('lease --job job-7 quiet', D.resource_rules('job-7'))

    def test_sandboxed_worker_gets_its_window_from_its_runner(self):
        jd, meta = make_job(self.td, 'job-q')
        D.take_slot('game', 'job-b')
        make_job(self.td, 'job-b')
        tail = D.ActivityTail(meta, jd)
        lease = 'python "D:/x/delegate.py" lease --job job-q quiet --max-minutes 20'
        with open(jd / 'events.jsonl', 'a', encoding='utf-8') as f:
            f.write(json.dumps(codex_command('item.started', lease)) + '\n')
        tail.pump()
        self.assertEqual(tail.wanted, {'quiet': dict(minutes=20, kinds=[])})
        self.assertIn('waiting for game: job-b', json.loads((jd / 'lease.wait').read_text())['quiet'])
        with patch.object(D, 'take_slot', side_effect=OSError):
            self.assertIn('NOT YET: quiet window queued',
                          self.lease(job='job-q', holder=None, max_minutes=20))
        D.free_slots('job-b')
        tail.grant()
        self.assertEqual(tail.wanted, {})
        with patch.object(D, 'take_slot', side_effect=OSError):
            self.assertIn('GRANTED: quiet window', self.lease(job='job-q', holder=None, max_minutes=20))

    def test_runner_warns_before_the_window_ends(self):
        jd, meta = make_job(self.td, 'job-q')
        meta['max_minutes'] = 60
        now = time.time()
        D.take_slot('quiet', 'job-q', minutes=10)
        minder = D.Minder(jd, meta, now=now)
        with patch.object(D, 'send') as send:
            minder.check_quiet(now + 60)
            send.assert_not_called()
            minder.check_quiet(now + 10 * 60 - 200)
            minder.check_quiet(now + 10 * 60 - 100)
        self.assertEqual(send.call_count, 1)
        self.assertIn('QUIET WINDOW ENDING', send.call_args[0][2])


if __name__ == '__main__':
    unittest.main()
