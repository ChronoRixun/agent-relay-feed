# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 ChronoRixun
"""Invented feed fixtures. Only timestamps change between snapshots."""
import time


_PROFILES = (
    ('gpt-sol-med', 'GPT-6.1-Sol (high)', 'codex', 'write'),
    ('gpt-astra-med', 'GPT-6-Astra (medium)', 'codex', 'write'),
    ('gpt-astra-xhigh', 'GPT-6-Astra (extra high)', 'codex', 'read'),
    ('kimi-k28', 'Kimi K2.8 Preview', 'kimi', 'full'),
)
_STEPS = (
    ('read', 'Read', 'auth/session.py', 'cat auth/session.py'),
    ('search', 'Search', 'token refresh callers', 'rg refresh_token src tests'),
    ('test', 'Run tests', 'tests/test_auth.py', 'pytest tests/test_auth.py -q'),
    ('git', 'git commit', 'Extract session validation', 'git commit -m "Extract session validation"'),
    ('build', 'Build', 'shop-api', 'npm run build'),
    ('code', 'Python snippet', 'check migration row counts', 'python -c "print(1200 == 1200)"'),
)
_RUNNING = (
    ('refactor-auth-module', 0, 23 * 60, 12, 34,
     'Session validation now lives in one helper. Auth tests pass; committing the refactor before checking the build.'),
    ('write-api-tests', 1, 17 * 60, 7, 27,
     'Added coverage for pagination, missing credentials and invalid payloads. Running the API suite now.'),
    ('review-pr-482', 2, 34 * 60, 11 * 60, 20,
     'Found a possible race in refresh-token rotation. Tracing concurrent callers before writing the review.'),
    ('migrate-db-schema', 3, 41 * 60, 20, 42,
     'Backfill and rollback both passed on sample data. Comparing row counts before the final migration check.'),
)
# Native Claude Code subagents: (icon, verb, detail, raw) steps as the transcript reader humanizes them.
_CLAUDE_STEPS = (
    ('read', 'Read', 'search/index.py', '~/code/shop-api/search/index.py'),
    ('search', 'Search', '“def rank_products”', 'Grep def rank_products'),
    ('agent', 'Start agent', 'researcher: Benchmark index options', 'Agent'),
    ('write', 'Edit', 'search/ranking.py', '~/code/shop-api/search/ranking.py'),
    ('test', 'Run tests', 'test_search.py', 'python -m pytest tests/test_search.py -q'),
    ('mcp', 'tracker: create issue', '', 'mcp__tracker__create_issue'),
)
_CLAUDE = (
    # name, agent type, model, depth, parent, age, idle, steps, state, finish age, note or result
    ('Plan the search rollout', 'general-purpose', 'Opus 5.5', 1, None, 29 * 60, 40, 18, 'running', None,
     'Ranking change is in; waiting for the benchmark before choosing the index.'),
    ('Benchmark index options', 'researcher', 'Sonnet 5.5', 2, 'Plan the search rollout', 21 * 60, 0, 9, 'done', 6 * 60,
     'Trigram index is 3x faster on sample queries; recommended with a size cap.'),
)
_FINISHED = (
    ('fix-pagination', 'done', 'Fixed cursor pagination; all 28 endpoint tests pass.'),
    ('add-health-endpoint', 'done', 'Added health and readiness endpoints with smoke tests.'),
    ('document-api-errors', 'done', 'Documented error codes and example responses.'),
    ('update-dependencies', 'done', 'Updated dependencies; build and test suite pass.'),
    ('cache-product-lookups', 'done', 'Added bounded lookup cache and expiry tests.'),
    ('review-checkout-flow', 'done', 'Reviewed checkout flow; two edge cases reported.'),
    ('simplify-config-loader', 'done', 'Simplified config parsing and preserved defaults.'),
    ('test-payment-webhooks', 'failed', 'Webhook integration tests failed: sample service unavailable.'),
    ('prototype-search-index', 'cancelled', 'Cancelled after comparing index options; no changes saved.'),
)
# Fields the bridge adds to every card: stage, open question, queue, result checks, review mark, time limit.
_EXTRA = dict(total_cost_usd=None, verdict=None, flags=0, provider=None, resumed_by=None, died=False, resume=None, max_minutes=None,
              phase=None, phase_since=None, phases=0, question=None, question_since=None, queued=0, reviewed=False)
_STAGES = {
    'refactor-auth-module': ('Reading the session code', 'Extracting the helper', 'Running auth tests'),
    'write-api-tests': ('Listing untested endpoints', 'Writing tests'),
    'review-pr-482': ('Reading the diff', 'Tracing refresh-token callers'),
    'migrate-db-schema': ('Backfill on sample data', 'Rollback rehearsal', 'Comparing row counts'),
}
_QUESTIONS = {
    'migrate-db-schema': 'Row counts differ by 3 on the sample copy (soft-deleted rows). '
                         'Count them as migrated, or stop here?',
}
_FLAGGED = ('update-dependencies',)


def demo_snapshot(hours=12, now=None):
    """Return the live snapshot shape using generic, reproducible example data."""
    now = time.time() if now is None else now

    def stamp(age):
        return time.strftime('%H:%M:%S', time.localtime(now - age))

    def job(name, profile_index, age, idle, steps, state='running', finish_age=None, result=None):
        profile, label, backend, mode = _PROFILES[profile_index]
        events = []
        for i in range(steps):
            # Spread commands evenly through the job; the last matches its idle age.
            event_age = age - (age - idle) * (i + 1) / steps
            icon, verb, detail, raw = _STEPS[i % len(_STEPS)]
            events.append(dict(t=stamp(event_age), kind='command', rc=0,
                               icon=icon, verb=verb, detail=detail, raw=raw, more=0))
        finished = None if finish_age is None else now - finish_age
        return dict(
            id='demo-' + name, name=name, profile=profile, label=label, backend=backend,
            mode=mode, cwd='~/code/shop-api', state=state, started=now - age,
            finished=finished, elapsed=age - (finish_age or 0),
            idle=idle if state == 'running' else None,
            stalled=state == 'running' and idle > 480, loop=False, retries=0, paused=False, waiting_for=None,
            now_msg=None, now_msg_t=None, current=events[-1],
            counts=dict(commands=steps, failed=0, files=steps // 4, messages=0, errors=0),
            events=events, progress=[], result=result, errors=[],
            source='relay', agent_type=None, depth=None, parent=None, tokens=None,
            **dict(_EXTRA, stages=[], after=[]),
        )

    def claude(name, kind, model, depth, parent, age, idle, steps, state, finish_age, text):
        events = []
        for i in range(steps):
            event_age = age - (age - max(idle, finish_age or 0)) * (i + 1) / steps
            icon, verb, detail, raw = _CLAUDE_STEPS[i % len(_CLAUDE_STEPS)]
            events.append(dict(t=stamp(event_age), kind='command', rc=0,
                               icon=icon, verb=verb, detail=detail, raw=raw, more=0))
        running = state == 'running'
        events.insert(-1, dict(t=stamp((finish_age or idle) + 30), kind='message', text=text))
        return dict(
            id='demo-claude-' + kind, name=name, profile=kind, label=model, backend='claude',
            mode=None, cwd='~/code/shop-api', state=state, started=now - age,
            finished=None if running else now - finish_age, elapsed=age - (finish_age or 0),
            idle=idle if running else None, stalled=False, loop=False, retries=0, paused=False, waiting_for=None,
            now_msg=text, now_msg_t=stamp((finish_age or idle) + 30), current=events[-1],
            counts=dict(commands=steps, failed=0, files=steps // 6, messages=1, errors=0),
            events=events, progress=[], result=None if running else text, errors=[],
            source='claude', agent_type=kind, depth=depth, parent=parent,
            tokens=dict(output=steps * 1400, context=60000 + steps * 2500),
            **dict(_EXTRA, stages=[], after=[]),
        )

    def staged(entry, names, age):
        """Give a job the stages it named so far, evenly spaced over its run."""
        entry['stages'] = [dict(t=now - age + age * i / len(names), kind='phase', text=text)
                           for i, text in enumerate(names)]
        entry.update(phase=names[-1], phase_since=entry['stages'][-1]['t'], phases=len(names))

    jobs = []
    for name, profile, age, idle, steps, note in _RUNNING:
        entry = job(name, profile, age, idle, steps)
        staged(entry, _STAGES[name], age)
        if name in _QUESTIONS:
            entry.update(question=_QUESTIONS[name], question_since=now - idle)
            entry['stages'].append(dict(t=now - idle, kind='asked', text=_QUESTIONS[name]))
        entry['now_msg'] = note
        entry['now_msg_t'] = stamp(idle + 45)
        entry['counts']['messages'] = 4
        entry['progress'] = [f'{stamp(idle + 45)} {note}']
        entry['events'].insert(-1, dict(t=stamp(idle + 45), kind='message', text=note))
        entry['retries'] = 3 if profile == 1 else 0
        entry['max_minutes'] = 180      # the default time limit of a relay job
        jobs.append(entry)
    # The running Claude subagent sits second so it is visible beside the relay cards.
    for spec in _CLAUDE:
        if spec[8] == 'running':
            jobs.insert(1, claude(*spec))
        elif spec[9] < hours * 3600:
            jobs.append(claude(*spec))
    for i, (name, state, result) in enumerate(_FINISHED):
        finish_age = (i + 1) * 14 * 60
        if finish_age >= hours * 3600:
            continue
        entry = job(name, i % len(_PROFILES), finish_age + (12 + i * 3) * 60,
                    finish_age, 12 + i, state, finish_age, result)
        if state == 'failed':
            entry['counts']['failed'] = 1
            entry['current']['rc'] = 1
            entry['errors'] = [result]
        # What the result checks add: the worker's verdict, claims that did not check out, the owner's review mark.
        entry.update(verdict={'done': 'pass', 'failed': 'fail'}.get(state),
                     flags=1 if name in _FLAGGED else 0, reviewed=state == 'done' and i >= 3)
        jobs.append(entry)
    native = claude('Inspect parser behavior', 'session', 'GPT-6.1-Sol (high)', 0, None,
                    12 * 60, 4, 5, 'running', None, 'Agent reported progress')
    native.update(id='codex-019aaa00-0000-7000-8000-000000000001', source='codex', backend='codex')
    child = claude('Check parser edge cases', 'worker', 'GPT-6.1-Sol (medium)', 1, native['name'],
                   9 * 60, 8, 4, 'running', None, 'Agent reported progress')
    child.update(id='codex-019aaa00-0000-7000-8000-000000000002', source='codex', backend='codex')
    jobs.extend([native, child])

    # The shape of leases.snapshot() plus the owner programs that keep a resource closed.
    slots = [
        dict(name='build', slots=1, rule=None,
             held=[dict(slot=1, holder='demo-refactor-auth-module', value=None, since=now - 4 * 60)],
             waiting=[dict(holder='demo-write-api-tests', since=now - 2 * 60)], baseline=None, restored=None, closed=[]),
        dict(name='test-database', slots=2, rule=None,
             held=[dict(slot=1, holder='demo-migrate-db-schema', value=None, since=now - 31 * 60)],
             waiting=[], baseline=now - 31 * 60, restored=None, closed=[]),
    ]
    return dict(now=now, jobs=jobs, slots=slots, stall=480, can_answer=False, checkpoint_minutes=10,
                holders=[dict(holder='nightly-soak', what=[('longtest', 1, False)], since=now - 2700, card='Soak the sync service')],
                api_spend=dict(month=6.4, budget=50), nous_spend=dict(month=0.42, budget=10),
                process_panel=True, processes=[
        dict(pid='4201', name='node.exe', path='~/code/shop-api/tools/node.exe',
             who='dev server (you)', owner_kind='owner'),
        dict(pid='4202', name='pytest', path='~/code/shop-api/.venv/bin/pytest',
             who='write-api-tests', owner_kind='agent'),
    ])


def demo_plan(now=None):
    """The plan board's shape (see feed.plan_snapshot) with invented cards."""
    now = time.time() if now is None else now

    def card(i, title, column, state='planned', place=None, **extra):
        base = dict(id=f'c-20260101-0900{i:02d}-{i:04x}', title=title, state=state, agent=None, needs=[], notes='',
                    links=[], brief=None, cwd=None, owner=None, question=None, answer=None, job=None,
                    added_by='supervisor', created=now - 86400 + i * 600, updated=now - 3600 + i * 60, nudged=None,
                    started=None, place=place, column=column, session=None, status=None, done_at=None, done_note=None)
        base.update(extra)
        return base

    cards = [
        card(1, 'Add retry to the uploader', 'planned', place=1, agent='gpt-luna-med', needs=['build'],
             brief='briefs/uploader-retry.md', notes='Discussed on Monday: retry three times with backoff, then fail loudly.',
             links=['docs/design/uploader.md']),
        card(2, 'Soak test the sync service', 'planned', place=2, agent='nous-deepseek-flash', needs=['longtest'],
             question=dict(text='The build slot is busy for another hour. Run this first instead of #1?',
                           by='supervisor', t=now - 300)),
        card(3, 'Rewrite the settings page', 'planned', state='held', place=3, agent='gpt-astra-high',
             notes='Waiting on the new design.', group='later'),
        card(4, 'Plan the next release', 'planned', place=4, session='planning session',
             status="needs the owner's go", for_owner=True),
        card(8, 'Migrate the settings store', 'running', state='working', session='backend session',
             status='halfway: reads done, writes next', started=now - 5400,
             auto='running now on this PC (build) since ' + time.strftime('%H:%M', time.localtime(now - 1500))),
        card(9, 'Write the onboarding guide', 'done', state='done', session='docs session', started=now - 20000,
             done_at=now - 4000, done_note='merged as the new guide', ended=now - 4000),
        card(5, 'Fix the flaky login test', 'running', state='started', job='20260101-093000-gpt-astra-med-1a2b',
             job_state='running', phase='running the test suite', label='GPT (medium)', elapsed=1260, started=now - 1260),
        card(6, 'Profile the import step', 'look', state='started', job='20260101-080000-gpt-sol-high-3c4d',
             job_state='done', verdict='partial', flags=1, label='GPT Sol (high)', elapsed=2400, started=now - 7200),
        card(7, 'Update the API client', 'done', state='started', job='20260101-070000-gpt-luna-med-5e6f',
             job_state='done', verdict='pass', label='GPT Luna (medium)', elapsed=540, started=now - 10800,
             reviewed=True, ended=now - 10260),
    ]
    log = [dict(t=now - 3000, card=cards[1]['id'], title=cards[1]['title'], by='owner', what='moved from #3 to #2'),
           dict(t=now - 300, card=cards[1]['id'], title=cards[1]['title'], by='supervisor',
                what='asked: The build slot is busy for another hour. Run this first instead of #1?')]
    return dict(now=now, cards=cards, log=log, can_edit=False, running=1, cap=3, quiet=[], owner='supervisor', demo=True,
                uncarded=[dict(holder='nightly-soak', what=['longtest'], since=now - 7200)],
                next=cards[0]['id'])
