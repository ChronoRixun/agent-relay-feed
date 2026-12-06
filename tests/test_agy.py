# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 ChronoRixun
"""The Antigravity CLI (agy) backend. No real agy runs: the CLI below is a synthetic stand-in that
prints events in the shapes agy 1.5 prints."""
import argparse
import contextlib
import io
import json
import os
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import delegate as D
import delegate_config as C
from tests.helpers import temporary_directory
from tests.test_phase import make_job

FAKE_AGY = r'''
import json, os, sys, time
from pathlib import Path
Path('argv.json').write_text(json.dumps(sys.argv[1:]))
line = sys.stdin.readline()
msg = json.loads(line)
assert msg['event'] == 'user' and 'task body' in msg['message']['content'], line
case = os.environ.get('FAKE_CASE', 'success')
def emit(kind, **payload):
    event = {'event': kind, kind: dict(payload, conversation_id='conv-1')}
    if kind == 'init':
        event['conversation_id'] = 'conv-1'
    print(json.dumps(event), flush=True)
emit('init', cwd=os.getcwd(), tools=['run_command', 'write_file'], permission_mode='request-review')
emit('step_update', step_index=0, state='DONE', step_type='user_input')
if case == 'denied':
    emit('step_update', step_index=1, state='ACTIVE', step_type='tool', tool_name='run_command',
         tool_info={'name': 'run_command', 'parameters': {'CommandLine': 'git status'}})
    emit('step_update', step_index=1, state='ERROR', step_type='tool', tool_name='run_command',
         tool_info={'name': 'run_command', 'parameters': {'CommandLine': 'git status'}})
    sys.stderr.write('jetski: no output produced - a tool required the "command" permission\n')
    emit('result', status='SUCCESS', response='', num_turns=1, usage={'input_tokens': 5, 'output_tokens': 0},
         denied_actions=[{'action': 'command', 'display_name': 'Bash'}])
    sys.exit(0)
if case == 'slow':
    time.sleep(3)
    Path('should-not-exist').write_text('the worker outlived its runner')
    sys.exit(0)
if case == 'error':
    emit('result', status='ERROR', error={'type': 'quota', 'message': 'weekly limit reached'}, response='')
    sys.exit(1)
emit('step_update', step_index=1, state='ACTIVE', step_type='tool', tool_name='write_file',
     tool_info={'name': 'write_file', 'parameters': {'TargetFile': 'out.txt', 'Content': 'x'}})
emit('step_update', step_index=1, state='DONE', step_type='tool', tool_name='write_file',
     tool_info={'name': 'write_file', 'parameters': {'TargetFile': 'out.txt', 'Content': 'x'}, 'output': 'Created file.'})
for piece in ('All ', 'done.'):
    emit('step_update', step_index=2, state='ACTIVE', step_type='agent_response', text_delta=piece)
emit('step_update', step_index=2, state='DONE', step_type='agent_response', text_delta='')
emit('result', status='SUCCESS', response='All done.', num_turns=1, duration_seconds=1.5,
     usage={'input_tokens': 120, 'output_tokens': 7})
'''


def step(index, kind, state, **extra):
    return {'event': 'step_update', 'step_update': dict(step_index=index, step_type=kind, state=state, **extra)}


def tool(index, state, command, **extra):
    info = dict(name='run_command', parameters={'CommandLine': command}, **extra)
    return step(index, 'tool', state, tool_name='run_command', tool_info=info)


class AgyCommandTests(unittest.TestCase):
    def setUp(self):
        self.tmp = temporary_directory()
        self.td = Path(self.tmp.__enter__())
        self.patches = contextlib.ExitStack()
        self.patches.enter_context(patch.object(D, 'find_agy', return_value='agy'))
        self.patches.enter_context(patch.object(D, 'DELEGATE_ROOT', self.td / 'storage'))

    def tearDown(self):
        self.patches.close()
        self.tmp.__exit__(None, None, None)

    def meta(self, mode, **extra):
        meta = dict(D.PROFILES['agy-hydrogen'], mode=mode, cwd=str(self.td / 'work'), add_dirs=[str(self.td / 'other')],
                    progress_file=str(self.td / 'agents' / 'progress' / 'job.md'))
        meta.update(extra)
        return meta

    def settings(self, cmd):
        return json.loads(cmd[cmd.index('--settings') + 1])['permissions']

    def test_write_mode_is_auto_in_the_sandbox(self):
        jd = self.td / 'jobs' / 'job-w'
        cmd = D.build_agy_cmd(self.meta('write'), jd)
        self.assertEqual(cmd[:6], ['agy', '--print=', '--input-format', 'stream-json', '--output-format', 'stream-json'])
        self.assertEqual(cmd[cmd.index('--model') + 1], 'gemini-4-hydrogen-high')
        self.assertEqual(cmd[cmd.index('--mode') + 1], 'auto')
        self.assertIn('--sandbox', cmd)
        self.assertNotIn('--dangerously-skip-permissions', cmd)
        self.assertEqual(cmd[cmd.index('--add-dir') + 1], str(self.td / 'other'))
        rules = self.settings(cmd)
        # the job folder (questions, temp files), the progress folder and the extra directory are writable
        for folder in (jd, self.td / 'agents' / 'progress', self.td / 'other'):
            self.assertIn(f'write_file({folder})', rules['allow'])
        # the bridge itself and its config are readable, so phase / ask / check run inside the sandbox
        self.assertIn(f'read_file({Path(D.__file__).resolve().parent})', rules['allow'])
        self.assertIn(f"read_file({self.td / 'storage' / 'config.json'})", rules['allow'])
        self.assertNotIn('deny', rules)

    def test_accept_edits_is_kept_for_write_jobs_only(self):
        jd = self.td / 'jobs' / 'job-e'
        cmd = D.build_agy_cmd(self.meta('write', agy_mode='accept-edits'), jd)
        self.assertEqual(cmd[cmd.index('--mode') + 1], 'accept-edits')
        cmd = D.build_agy_cmd(self.meta('read', agy_mode='accept-edits'), jd)
        self.assertEqual(cmd[cmd.index('--mode') + 1], 'auto')

    def test_read_mode_denies_writes_to_the_working_folders(self):
        jd = self.td / 'jobs' / 'job-r'
        cmd = D.build_agy_cmd(self.meta('read'), jd)
        self.assertIn('--sandbox', cmd)
        rules = self.settings(cmd)
        self.assertEqual(rules['deny'], [f"write_file({self.td / 'work'})", f"write_file({self.td / 'other'})"])
        self.assertNotIn(f"write_file({self.td / 'other'})", rules['allow'])
        self.assertIn(f'write_file({jd})', rules['allow'])

    def test_full_mode_skips_permissions_and_the_sandbox(self):
        cmd = D.build_agy_cmd(self.meta('full'), self.td / 'jobs' / 'job-f')
        self.assertIn('--dangerously-skip-permissions', cmd)
        self.assertNotIn('--sandbox', cmd)
        self.assertNotIn('--settings', cmd)
        self.assertNotIn('--mode', cmd)

    def test_resume_continues_the_conversation(self):
        cmd = D.build_agy_cmd(self.meta('write', resume_session='conv-9'), self.td / 'jobs' / 'job-c')
        self.assertEqual(cmd[-2:], ['--conversation', 'conv-9'])

    def test_a_python_stand_in_runs_under_this_interpreter(self):
        with patch.object(D, 'find_agy', return_value=str(self.td / 'fake_agy.py')):
            cmd = D.build_agy_cmd(self.meta('write'), self.td / 'jobs' / 'job-p')
        self.assertEqual(cmd[:2], [D.sys.executable, str(self.td / 'fake_agy.py')])

    def test_the_prompt_is_one_stream_json_line(self):
        text = D.agy_input('line one\n"quoted"')
        self.assertTrue(text.endswith('\n'))
        self.assertEqual(text.count('\n'), 1)
        self.assertEqual(json.loads(text), {'event': 'user', 'message': {'content': 'line one\n"quoted"'}})

    def test_find_agy_prefers_the_environment_then_path(self):
        self.patches.close()          # the real find_agy from here on
        self.patches = contextlib.ExitStack()
        with patch.dict(os.environ, DELEGATE_AGY='C:/tools/agy.exe'):
            self.assertEqual(D.find_agy(), 'C:/tools/agy.exe')
        env = {k: v for k, v in os.environ.items() if k != 'DELEGATE_AGY'}
        with patch.dict(os.environ, env, clear=True), patch.object(D.shutil, 'which', return_value='/bin/agy'):
            self.assertEqual(D.find_agy(), '/bin/agy')
        with patch.dict(os.environ, dict(env, LOCALAPPDATA=str(self.td)), clear=True), \
                patch.object(D.shutil, 'which', return_value=None):
            with self.assertRaisesRegex(RuntimeError, 'DELEGATE_AGY'):
                D.find_agy()
            exe = self.td / 'agy' / 'bin' / 'agy.exe'
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b'')
            self.assertEqual(D.find_agy(), str(exe))


class AgyEventTests(unittest.TestCase):
    def events(self, td, *events):
        path = Path(td) / 'events.jsonl'
        path.write_text(''.join(json.dumps(e) + '\n' for e in events), encoding='utf-8')
        return D.parse_events('agy', path)

    def test_result_gives_session_and_report(self):
        with temporary_directory() as td:
            session, msg, errors = self.events(td, {'event': 'init', 'conversation_id': 'conv-1', 'init': {}},
                                               {'event': 'result', 'result': dict(status='SUCCESS', response='Report.')})
        self.assertEqual((session, msg, errors), ('conv-1', 'Report.', []))

    def test_a_refusal_is_an_error_with_a_fix(self):
        with temporary_directory() as td:
            _, msg, errors = self.events(td, {'event': 'result', 'result': dict(
                conversation_id='conv-2', status='SUCCESS', response='',
                denied_actions=[{'action': 'command', 'display_name': 'Bash'}])})
        self.assertIsNone(msg)
        self.assertEqual(len(errors), 1)
        self.assertIn('Antigravity refused: command (Bash)', errors[0])
        self.assertIn('--mode write', errors[0])

    def test_a_failed_status_is_an_error(self):
        with temporary_directory() as td:
            _, _, errors = self.events(td, {'event': 'result', 'result': dict(
                status='ERROR', error={'type': 'quota', 'message': 'weekly limit reached'})})
        self.assertEqual(errors, ['Antigravity status ERROR: weekly limit reached'])

    def test_summaries(self):
        self.assertEqual(D.summarize_event('agy', {'event': 'init', 'conversation_id': 'c', 'init': {
            'permission_mode': 'request-review'}}), 'session c (permission mode request-review)')
        self.assertEqual(D.summarize_event('agy', {'event': 'result', 'result': dict(
            status='SUCCESS', usage={'input_tokens': 3, 'output_tokens': 4})}), 'turn completed (input 3 / output 4 tokens)')
        self.assertIsNone(D.summarize_event('agy', tool(1, 'DONE', 'dir')))
        self.assertEqual(D.agy_tool_text({'name': 'view_file', 'parameters': {'AbsolutePath': 'C:/a.txt'}}),
                         'view_file: C:/a.txt')
        self.assertEqual(D.agy_tool_text({'name': 'list_dir', 'parameters': None}), 'list_dir')


class AgyTailTests(unittest.TestCase):
    def patched(self, root):
        return patch.multiple(D, JOBS_ROOT=Path(root) / 'jobs', AGENTS_ROOT=Path(root) / 'agents',
                              runner_alive=lambda st: True, ASK_POLL_S=0.05)

    def test_steps_become_activity_and_a_question_shows_while_it_waits(self):
        with temporary_directory() as td, self.patched(td):
            jd, meta = make_job(td, 'job-a', backend='agy')
            tail = D.ActivityTail(meta, jd)
            self.assertTrue(tail.sandboxed)

            def feed(*events):
                with open(jd / 'events.jsonl', 'a', encoding='utf-8') as f:
                    f.writelines(json.dumps(e) + '\n' for e in events)
                tail.pump()

            ask = 'python "D:/x/delegate.py" ask --job job-a "Red or blue?"'
            feed({'event': 'init', 'conversation_id': 'conv-1', 'init': {'permission_mode': 'request-review'}},
                 tool(1, 'ACTIVE', ask))
            self.assertEqual(tail.session, 'conv-1')
            self.assertEqual(D.open_question(jd)['text'], 'Red or blue?')
            feed(tool(1, 'ACTIVE', ask))                  # repeated updates of the same step: still one question
            self.assertEqual([e['kind'] for e in D.read_journal(jd)], ['asked'])
            feed(step(2, 'agent_response', 'ACTIVE', text_delta='Half '),
                 step(2, 'agent_response', 'ACTIVE', text_delta='a sentence.'),
                 step(2, 'agent_response', 'DONE', text_delta=''),
                 tool(3, 'ERROR', 'git push'))
            log = Path(meta['activity_file']).read_text(encoding='utf-8')
            self.assertIn('message: Half a sentence.', log)
            self.assertIn('tool run_command: git push  [error refused or failed:', log)
            self.assertNotIn('tool run_command: python', log)       # the question is still running

    def test_full_mode_workers_take_their_own_slots(self):
        with temporary_directory() as td, self.patched(td):
            jd, meta = make_job(td, 'job-f', backend='agy')
            self.assertFalse(D.ActivityTail(dict(meta, mode='full'), jd).sandboxed)


class AgyRunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = temporary_directory()
        self.root = Path(self.tmp.__enter__())
        self.storage = self.root / 'storage'
        self.cli = self.root / 'fake_agy.py'
        self.cli.write_text(FAKE_AGY, encoding='utf-8')
        self.patches = contextlib.ExitStack()
        self.patches.enter_context(patch.object(D, 'DELEGATE_ROOT', self.storage))
        self.patches.enter_context(patch.object(D, 'JOBS_ROOT', self.storage / 'jobs'))
        self.patches.enter_context(patch.object(D, 'AGENTS_ROOT', self.storage / 'agents'))
        self.patches.enter_context(patch.dict(D.CONFIG, dict(C.DEFAULTS)))
        self.patches.enter_context(patch.dict(os.environ, DELEGATE_AGY=str(self.cli)))

    def tearDown(self):
        self.patches.close()
        self.tmp.__exit__(None, None, None)

    def run_job(self, case='success', mode='write'):
        name = f'job-{case}'
        jd = D.JOBS_ROOT / name
        jd.mkdir(parents=True)
        ap = D.agent_paths('agy-hydrogen', name)
        for key in ('activity', 'report', 'progress'):
            ap[key].parent.mkdir(parents=True, exist_ok=True)
        ap['activity'].write_text('', encoding='utf-8')
        meta = dict(profile='agy-hydrogen', **D.PROFILES['agy-hydrogen'], mode=mode, cwd=str(self.root),
                    add_dirs=[], created=1, max_minutes=1, job_id=name,
                    activity_file=str(ap['activity']), progress_file=str(ap['progress']))
        D.save_json(jd / 'meta.json', meta)
        (jd / 'prompt.md').write_text('task body', encoding='utf-8')
        with patch.dict(os.environ, FAKE_CASE=case):
            D.cmd_runner(argparse.Namespace(jobdir=str(jd)))
        return jd, meta, D.load_json(jd / 'status.json')

    def test_a_job_runs_to_its_report(self):
        jd, meta, st = self.run_job()
        self.assertEqual(st['state'], 'done', st)
        self.assertEqual(st['session_id'], 'conv-1')
        argv = json.loads((self.root / 'argv.json').read_text())
        self.assertIn('--sandbox', argv)
        self.assertEqual(argv[argv.index('--mode') + 1], 'auto')
        log = Path(meta['activity_file']).read_text(encoding='utf-8')
        self.assertIn('tool write_file: out.txt', log)
        self.assertIn('message: All done.', log)
        self.assertIn('turn completed (input 120 / output 7 tokens)', log)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            D.report(jd)
        self.assertIn('All done.', out.getvalue())

    def test_a_refused_command_fails_the_job_and_says_how_to_fix_it(self):
        jd, meta, st = self.run_job('denied', mode='read')
        self.assertEqual(st['state'], 'failed', st)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            D.report(jd)
        self.assertIn('Antigravity refused: command (Bash)', out.getvalue())

    def test_a_runner_that_crashes_stops_its_worker(self):
        with patch.object(D, 'POLL_S', 0.2),                 patch.object(D.ActivityTail, 'pump', side_effect=RuntimeError('synthetic runner fault')):
            _, _, st = self.run_job('slow')
        self.assertEqual(st['state'], 'failed', st)
        self.assertIn('runner error', st['errors'][0])
        self.assertIn('the worker was stopped with its runner', st['errors'])
        time.sleep(3.5)
        self.assertFalse((self.root / 'should-not-exist').exists())

    def test_a_provider_error_fails_the_job(self):
        _, _, st = self.run_job('error')
        self.assertEqual(st['state'], 'failed', st)


class AgyRunArgumentTests(unittest.TestCase):
    def run_args(self, profile='agy-hydrogen', **kw):
        base = dict(profile=profile, mode='write', agy_mode=None, approved=None, max_usd=None, prompt_file='-')
        base.update(kw)
        return SimpleNamespace(**base)

    def refused(self, args):
        with self.assertRaises(SystemExit) as caught:
            D.cmd_run(args)
        return str(caught.exception.code)

    def test_agy_mode_only_for_agy_write_jobs(self):
        self.assertIn('only to Antigravity', self.refused(self.run_args('kimi-k3', agy_mode='accept-edits')))
        self.assertIn('only to --mode write', self.refused(self.run_args(mode='read', agy_mode='accept-edits')))

    def test_no_spend_flags_and_a_missing_cli_is_refused_before_the_job(self):
        self.assertIn('do not apply to Antigravity', self.refused(self.run_args(approved='me / now / test')))
        self.assertIn('do not apply to Antigravity', self.refused(self.run_args(max_usd=1.0)))
        with patch.object(D, 'find_agy', side_effect=RuntimeError('Antigravity CLI (agy) not found')):
            self.assertIn('not found', self.refused(self.run_args()))

    def test_profiles_say_which_plan_they_need(self):
        agy = {k: v for k, v in D.PROFILES.items() if v['backend'] == 'agy'}
        self.assertEqual(agy['agy-hydrogen']['plan'], 'free')
        self.assertTrue(all(v['plan'] in ('free', 'pro') for v in agy.values()))
        self.assertEqual(D.AGY_WRITE_MODES, ('auto', 'accept-edits'))


if __name__ == '__main__':
    unittest.main()
