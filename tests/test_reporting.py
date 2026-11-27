# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 ChronoRixun
"""What a supervisor is told: one reply per relay job, the flags themselves, the approval that was
recorded, and the temp files a worker left behind in its own folder."""
import contextlib
import io
import json
import os
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import delegate as D
import install_agents as I
from tests.helpers import temporary_directory
from tests.test_phase import make_job


def call(fn, **kw):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        fn(SimpleNamespace(**kw))
    return out.getvalue()


class RelayTemplateTests(unittest.TestCase):
    def setUp(self):
        spec = next(s for s in I.SPECS if s['name'] == 'gpt-sol62-high')
        self.text = I.generate(spec, home=Path('/home/sam'), delegate=Path('/opt/relay/delegate.py'),
                               python='/usr/bin/python3', plugin=True)

    def test_a_relay_waits_in_the_foreground_and_replies_once(self):
        self.assertNotIn('run_in_background: true', self.text)
        self.assertIn('wait <job id> --wait 580', self.text)
        self.assertIn('Reply exactly once, when the job has finished', self.text)

    def test_a_relay_passes_on_the_checks_and_the_approval(self):
        for word in ('`FLAG:`', '`VERDICT:`', '`APPROVAL RECORDED:`', '`TEMP LEFT:`', '`FIX:`', 'never drop a `FLAG` line'):
            with self.subTest(word=word):
                self.assertIn(word, self.text)

    def test_output_folders_are_passed_as_extra_write_paths(self):
        self.assertIn('every folder the caller wants a report or other output saved in', self.text)


class ReportTests(unittest.TestCase):
    def setUp(self):
        self._td = temporary_directory()
        self.td = Path(self._td.__enter__())
        self.addCleanup(self._td.__exit__, None, None, None)
        for p in (patch.multiple(D, JOBS_ROOT=self.td / 'jobs', AGENTS_ROOT=self.td / 'agents', DELEGATE_ROOT=self.td),
                  patch.dict(D.CONFIG, claude_agents_enabled=False, codex_agents_enabled=False)):
            p.start()
            self.addCleanup(p.stop)

    def flagged_job(self, job_id, n):
        jd, _ = make_job(self.td, job_id, state='done', verdict='pass', flags=n)
        findings = [dict(ok=True, text='commit exists')] + [dict(ok=False, text=f'claim {i} did not hold') for i in range(n)]
        (jd / 'result.json').write_text(json.dumps(dict(data={'verdict': 'pass'}, findings=findings, flags=n)), encoding='utf-8')
        return jd

    def test_the_board_says_what_was_flagged(self):
        self.flagged_job('job-two', 2)
        self.flagged_job('job-five', 5)
        board = call(D.cmd_board, hours=12)
        self.assertIn('done / pass, 2 FLAGGED', board)
        self.assertIn('      FLAG: claim 0 did not hold', board)
        self.assertIn('      FLAG: claim 1 did not hold', board)
        self.assertNotIn('commit exists', board)
        self.assertIn('(+2 more:', board)                   # five flags: three shown, then where the rest are
        self.assertIn('status job-five', board)

    def test_report_shows_the_recorded_approval_and_the_update_fix(self):
        jd, meta = make_job(self.td, 'job-api', state='failed', backend='claude-api',
                            errors=['Claude Code 2.0.50 does not support this model; 2.1.280 or newer required'])
        meta.update(approved='Sam / today / parser fix', cli_version='2.0.50')
        (jd / 'meta.json').write_text(json.dumps(meta), encoding='utf-8')
        with contextlib.redirect_stdout(io.StringIO()) as out:
            D.report(jd)
        text = out.getvalue()
        self.assertIn('APPROVAL RECORDED: Sam / today / parser fix  (Claude Code 2.0.50)', text)
        self.assertIn('FIX: the installed Claude Code is too old', text)
        self.assertIn('claude update', text)


class JobTempTests(unittest.TestCase):
    def setUp(self):
        self._td = temporary_directory()
        self.td = Path(self._td.__enter__())
        self.addCleanup(self._td.__exit__, None, None, None)
        for p in (patch.multiple(D, JOBS_ROOT=self.td / 'jobs', AGENTS_ROOT=self.td / 'agents', DELEGATE_ROOT=self.td),):
            p.start()
            self.addCleanup(p.stop)

    def test_workers_get_a_temp_folder_of_their_own(self):
        jd = self.td / 'jobs' / 'job-a'
        env = D.with_job_temp({'TEMP': 'C:/Users/sam/AppData/Local/Temp'}, jd, dict(backend='kimi', mode='write'))
        self.assertEqual({env['TEMP'], env['TMP'], env['TMPDIR']}, {str(jd / 'tmp')})
        self.assertTrue((jd / 'tmp').is_dir())
        # a read-only Codex sandbox could not write there, so its TEMP is left as it was
        kept = D.with_job_temp({'TEMP': 'C:/t'}, jd, dict(backend='codex', mode='read'))
        self.assertEqual(kept, {'TEMP': 'C:/t'})

    def test_codex_may_write_its_temp_folder_and_the_prompt_says_where_it_is(self):
        jd, meta = make_job(self.td, 'job-c')
        meta.update(mode='write', add_dirs=[], job_id='job-c')
        with patch.object(D, 'find_codex', return_value='codex'), patch.object(D, 'codex_tool_overrides', return_value=[]):
            cmd = D.build_codex_cmd(meta, jd)
        roots = next(c for c in cmd if c.startswith('sandbox_workspace_write.writable_roots='))
        self.assertIn(json.dumps(str(jd / 'tmp')), roots)
        prompt = D.build_prompt(None, dict(meta, cwd='/work'), 'Do the task.', [])
        self.assertIn(f'TEMP and TMP point to {self.td / "jobs" / "job-c" / "tmp"}', prompt)
        read_only = D.build_prompt(None, dict(meta, cwd='/work', mode='read'), 'Do the task.', [])
        self.assertNotIn('TEMP and TMP point to', read_only)

    def test_leftovers_are_listed_in_the_report(self):
        jd, _ = make_job(self.td, 'job-d', state='done')
        with contextlib.redirect_stdout(io.StringIO()) as out:
            D.report(jd)
        self.assertNotIn('TEMP LEFT', out.getvalue())
        (jd / 'tmp' / 'fixture').mkdir(parents=True)
        (jd / 'tmp' / 'fixture' / 'cert.pem').write_bytes(b'x' * 2048)
        (jd / 'tmp' / 'stage1.log').write_text('log', encoding='utf-8')
        with contextlib.redirect_stdout(io.StringIO()) as out:
            D.report(jd)
        self.assertIn(f'TEMP LEFT: 2 files (0.0 MB) in {jd / "tmp"}', out.getvalue())


if __name__ == '__main__':
    unittest.main()
