# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 ChronoRixun
"""Slots for things on one machine that agents must not use at the same time: a build, a copy of
an application under test, an emulator. The `resources` config key names them:

    "resources": {
      "build":     {"slots": 1, "rule": "any compiler or full test-suite run"},
      "test-copy": {"slots": 2, "values": ["/work/copy-1", "/work/copy-2"],
                    "yield_to": ["TheApp.exe"], "rule": "launching the application under test",
                    "baseline": {"registry": ["HKCU\\Software\\Vendor\\TheApp"]}}
    }

`slots` is how many holders at once; `values` (optional, one per slot) is what a holder is handed,
such as its own folder; `yield_to` (optional) names programs of the machine's owner: while one of
them runs and is not an agent's own, nobody is granted a slot; `baseline` (optional, see
baseline.py) is state all holders share: saved when the first holder arrives, put back when the
last one leaves. A slot belongs to a holder: a job id (freed when that job ends) or a free-form
name (freed when its time-to-live runs out). A holder may ask for several slots at once.

A quiet window (`quiet_acquire`) reserves every slot of several resources at once, for a fixed
time: for example a timing run that needs nothing else compiling or running. Resources with
`"quiet": true` are the ones it takes unless it names others. While it is queued, other holders
get no new slots of those resources, so a stream of short leases cannot starve it; slots already
held run out normally.

The state is one JSON file under a lock, so any process on the machine can take part.
"""
import contextlib
import json
import os
import time
from pathlib import Path

import baseline

STATE = "leases.json"
DEFAULT_TTL_S = 3 * 3600        # for holders that are not jobs: renew by leasing again
WAITING = "_waiting"            # state key: who asked for a slot and was refused
WAITING_FRESH_S = 15 * 60       # a refused holder counts as waiting this long after it last asked
WAITING_WRITE_S = 20            # how often a repeated refusal is written down again
QUIET = "quiet"                 # what a quiet-window request is called in `lease` and `release`
QUIET_KEY = "_quiet"            # state key: quiet-window requests, oldest first
QUIET_MAX_MINUTES = 480


@contextlib.contextmanager
def locked(root, name="leases.lock"):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    with (root / name).open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            deadline = time.monotonic() + 30
            while True:
                try:
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() > deadline:
                        raise OSError(f"{name} timed out") from None
                    time.sleep(.05)
            try:
                yield
            finally:
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def load(root):
    try:
        data = json.loads((Path(root) / STATE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _save(root, state):
    path = Path(root) / STATE
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def _live(entries, is_job_alive, now):
    """Drop slots whose holder is gone: a job that ended, or a named holder past its time-to-live."""
    kept = []
    for e in entries if isinstance(entries, list) else []:
        if not isinstance(e, dict):
            continue
        if e.get("until") and now >= e["until"]:          # a quiet window's slots end with it
            continue
        if e.get("job"):
            if is_job_alive(e.get("holder")):
                kept.append(e)
        elif now - e.get("t", 0) < e.get("ttl", DEFAULT_TTL_S):
            kept.append(e)
    return kept


def _waiters(state, resource, is_job_alive, now):
    """{holder: record} of those refused a slot on the resource and still likely to want it."""
    found = (state.get(WAITING) or {}).get(resource)
    return {h: w for h, w in (found.items() if isinstance(found, dict) else [])
            if isinstance(w, dict) and now - w.get("seen", 0) < WAITING_FRESH_S
            and (not w.get("job") or is_job_alive(h))}


def _note_waiting(state, resource, holder, job, is_job_alive, now, ask=None):
    """Record a refusal, with what was asked for (`ask`: count, memory estimates, floor). Returns whether the
    state file needs writing (not on every retry)."""
    waiting = _waiters(state, resource, is_job_alive, now)
    mine = waiting.get(holder)
    fresh = mine is not None and now - mine.get("seen", 0) < WAITING_WRITE_S and mine.get("ask") == ask
    if not fresh:
        waiting[holder] = dict(since=(mine or {}).get("since", now), seen=now, job=bool(job))
        if ask:
            waiting[holder]["ask"] = ask
        state.setdefault(WAITING, {})[resource] = waiting
    return not fresh


def withdraw(root, holder, resource=None, quiet=False):
    """Take back this holder's place in the queue for one resource, or for all of them: it is no longer waiting,
    and asking again starts at the end. With quiet, its quiet-window request too, unless that was granted (a granted
    window is given back with release). Returns the resources it was waiting for."""
    gone = []
    with locked(root):
        state = load(root)
        for name, found in list((state.get(WAITING) or {}).items()):
            if (resource is None or name == resource) and isinstance(found, dict) and holder in found:
                found.pop(holder)
                gone.append(name)
        if quiet and resource in (None, QUIET):
            requests = state.get(QUIET_KEY) if isinstance(state.get(QUIET_KEY), list) else []
            keep = [q for q in requests if not (isinstance(q, dict) and q.get("holder") == holder and not q.get("granted"))]
            if len(keep) != len(requests):
                state[QUIET_KEY] = keep
                gone.append(QUIET)
        if gone:
            _save(root, state)
    return gone


def _stop_waiting(state, resource, holder):
    found = (state.get(WAITING) or {}).get(resource)
    if isinstance(found, dict):
        found.pop(holder, None)


def _quiet_live(state, is_job_alive, now):
    """Quiet-window requests still in force, oldest first: a granted one until its time is up, a
    queued one while its holder is alive and keeps asking (WAITING_FRESH_S)."""
    kept = []
    for q in state.get(QUIET_KEY) if isinstance(state.get(QUIET_KEY), list) else []:
        if not isinstance(q, dict) or not q.get("holder") or not isinstance(q.get("kinds"), list):
            continue
        if q.get("job") and not is_job_alive(q["holder"]):
            continue
        if (now >= q.get("until", 0)) if q.get("granted") else (now - q.get("seen", 0) >= WAITING_FRESH_S):
            continue
        kept.append(q)
    return kept


def _quiet_block(state, resource, holder, is_job_alive, now):
    """Why a quiet window keeps this holder from a new slot on the resource, or None. A holder
    that already has a slot of a queued window's resources may still take more: it would
    otherwise wait for the window while the window waits for it."""
    for q in _quiet_live(state, is_job_alive, now):
        if q["holder"] == holder or resource not in q["kinds"]:
            continue
        if q.get("granted"):
            left = max(1, round((q["until"] - now) / 60))
            return f"a quiet window is held by {q['holder']} for {left} more minute{'s' if left != 1 else ''}"
        if any(e.get("holder") == holder for k in q["kinds"] for e in _live(state.get(k), is_job_alive, now)):
            continue
        return (f"a quiet window for {q['holder']} is queued, and new slots of "
                f"{', '.join(q['kinds'])} wait behind it")
    return None


def _quiet_waiting_on(state, kinds, holder, is_job_alive, now):
    """{resource: [holders]} of other holders that a quiet window for `holder` waits for."""
    found = {}
    for k in kinds:
        others = sorted({str(e.get("holder")) for e in _live(state.get(k), is_job_alive, now) if e.get("holder") != holder})
        if others:
            found[k] = others
    return found


def holding(root, resource, holder, is_job_alive=lambda job: True, now=None):
    """Every slot this holder has on the resource, lowest first."""
    now = time.time() if now is None else now
    return sorted((e for e in _live(load(root).get(resource), is_job_alive, now) if e.get("holder") == holder),
                  key=lambda e: e.get("slot", 0))


def holders(root, is_job_alive=lambda job: True, now=None):
    """Every live slot: [dict(resource, holder, job, quiet, since)], quiet when it came with a quiet window."""
    now = time.time() if now is None else now
    state = load(root)
    return [dict(resource=name, holder=e.get("holder"), job=bool(e.get("job")), quiet=bool(e.get("quiet")),
                 since=e.get("t"))
            for name, entries in state.items() if name not in (WAITING, QUIET_KEY)
            for e in _live(entries, is_job_alive, now)]


def held(root, resource, holder, is_job_alive=lambda job: True, now=None):
    """This holder's (first) slot on the resource, if it has one."""
    return next(iter(holding(root, resource, holder, is_job_alive, now)), None)


def _granted(mine):
    mine = sorted(mine, key=lambda e: e.get("slot", 0))
    return dict(ok=True, slot=mine[0]["slot"], value=mine[0].get("value"), reason=None,
                slots=[e["slot"] for e in mine], values=[e.get("value") for e in mine])


def acquire(root, resources, resource, holder, *, job=True, is_job_alive=lambda job: True, blocked=None,
            ttl=None, now=None, count=1, registry=None, memory=None, need=None, drain=None, ask=None):
    """Take `count` slots (all of them or none). Returns dict(ok, slot, value, slots, values,
    reason); asking again for slots already held returns the same ones (and renews a named
    holder's time-to-live). The first holder of a resource with a `baseline` has that state saved
    before it is granted anything. `need` is this request's memory estimate, dict(gib, vram_gib),
    kept with the slots it gets; `memory(entries, now)` is asked, once a slot is free, whether the
    machine has the memory for one more holder (a reason when it has not), given the live holders.
    `drain(waiters, entries, now)` names a long waiter new leases must give way to: (holder, reason) or None;
    `ask` is what this request is recorded as asking for while it waits."""
    now = time.time() if now is None else now
    spec = resources.get(resource)
    if spec is None:
        known = ", ".join(sorted(resources)) or "none are configured"
        return dict(ok=False, slot=None, value=None, unknown=True,
                    reason=f"there is no resource named {resource!r} (known: {known})")
    total = int(spec.get("slots", 1))
    if not 1 <= count <= total:
        return dict(ok=False, slot=None, value=None, unknown=True,
                    reason=f"{resource} has {total} slot{'s' if total != 1 else ''}, so {count} can never be granted")
    values = spec.get("values") or []
    with locked(root):
        state = load(root)
        entries = _live(state.get(resource), is_job_alive, now)
        mine = [e for e in entries if e.get("holder") == holder]
        if len(mine) >= count:
            for e in mine:
                e["t"] = now if not e.get("job") else e.get("t", now)
                if ttl and not e.get("job"):
                    e["ttl"] = ttl      # a named holder asking again may ask for a new length
            state[resource] = entries
            _stop_waiting(state, resource, holder)
            _save(root, state)
            return _granted(mine)
        reason = _quiet_block(state, resource, holder, is_job_alive, now)
        if not reason and callable(drain):
            first = drain(_waiters(state, resource, is_job_alive, now), entries, now)
            if first and first[0] != holder:
                reason = first[1]
        # only now, with the file known to be writable and too few slots held, look at what
        # the owner is running (it can be slow)
        busy = None if reason else blocked() if callable(blocked) else blocked
        if busy:
            reason = "the owner of this machine is using it: " + ", ".join(busy)
        elif not reason:
            free = [n for n in range(1, total + 1) if n not in {e.get("slot") for e in entries}]
            missing = count - len(mine)
            if len(free) < missing:
                others = ", ".join(f"slot {e.get('slot')}: {e.get('holder')}"
                                   for e in sorted(entries, key=lambda e: e.get("slot", 0)))
                reason = (f"every slot is taken ({others})" if not free
                          else f"{missing} free slots are needed and {len(free)} {'is' if len(free) == 1 else 'are'} "
                               f"free ({others})")
            elif callable(memory) and (memory(entries, now) or None):
                reason = memory(entries, now)
            elif spec.get("baseline") and not baseline.is_open(root, resource):
                if entries:
                    # holders from before `baseline` was configured are mid-run, so what is there
                    # now may already be changed: wait until they have gone rather than save that
                    reason = ("its shared state is saved only once the holders that started before that was "
                              "set up have finished (" + ", ".join(sorted({str(e.get("holder")) for e in entries})) + ")")
                else:
                    # nobody is using it, so what is there now is the state to put back later
                    error = baseline.save(root, resource, spec["baseline"], now, registry)
                    if error:
                        reason = f"the shared state could not be saved first ({error})"
        if reason:
            wrote = _note_waiting(state, resource, holder, job, is_job_alive, now, ask)
            if wrote or state.get(resource) != entries:     # also records that dead holders were cleared
                state[resource] = entries
                _save(root, state)
            return dict(ok=False, slot=None, value=None, reason=reason)
        for i, slot in enumerate(free[:missing]):
            entry = dict(slot=slot, holder=holder, job=bool(job), t=now, granted=now,
                         value=values[slot - 1] if slot <= len(values) else None)
            if need and i == 0:         # the estimate goes with the first slot of the request
                entry.update({k: v for k, v in need.items() if v})
            if not job:
                entry["ttl"] = ttl or DEFAULT_TTL_S
            mine.append(entry)
            entries.append(entry)
        state[resource] = entries
        _stop_waiting(state, resource, holder)
        _save(root, state)
        return _granted(mine)


def quiet_acquire(root, resources, holder, kinds, minutes, *, job=True, is_job_alive=lambda job: True,
                  blocked=None, now=None, registry=None):
    """Reserve every slot of every resource in `kinds` for `minutes`, all at once or nothing.
    Until it can be granted the request is queued (other holders get no new slots of those
    resources, see _quiet_block), and the holder asks again to keep its place. Asking again once
    granted returns the same window; the time limit is not extended. Returns dict(ok, reason,
    until, waiting_on={resource: [holders]}, ahead=[earlier quiet holders])."""
    now = time.time() if now is None else now
    kinds = sorted(set(kinds))
    unknown = [k for k in kinds if k not in resources]
    if not kinds or unknown:
        known = ", ".join(sorted(resources)) or "none are configured"
        return dict(ok=False, unknown=True, until=None, waiting_on={}, ahead=[],
                    reason=(f"there is no resource named {', '.join(unknown)} (known: {known})" if unknown else
                            "no resources to reserve: name them with --kinds, or mark them \"quiet\": true in the config"))
    if not (isinstance(minutes, (int, float)) and 1 <= minutes <= QUIET_MAX_MINUTES):
        return dict(ok=False, unknown=True, until=None, waiting_on={}, ahead=[],
                    reason=f"a quiet window needs --max-minutes between 1 and {QUIET_MAX_MINUTES}")
    with locked(root):
        state = load(root)
        quiet = _quiet_live(state, is_job_alive, now)
        mine = next((q for q in quiet if q["holder"] == holder), None)
        if mine and mine.get("granted"):
            if state.get(QUIET_KEY) != quiet:
                state[QUIET_KEY] = quiet
                _save(root, state)
            return dict(ok=True, reason=None, until=mine["until"], kinds=mine["kinds"], waiting_on={}, ahead=[])
        write = state.get(QUIET_KEY) != quiet or mine is None or now - mine.get("seen", 0) >= WAITING_WRITE_S
        if mine is None:
            mine = dict(holder=holder, job=bool(job), since=now)
            quiet.append(mine)
        write = write or mine.get("kinds") != kinds or mine.get("minutes") != minutes
        mine.update(kinds=kinds, minutes=minutes, seen=now if write else mine.get("seen", now))
        state[QUIET_KEY] = quiet
        ahead = [q["holder"] for q in quiet[:quiet.index(mine)] if set(q["kinds"]) & set(kinds)]
        waiting_on = _quiet_waiting_on(state, kinds, holder, is_job_alive, now)
        reason = None
        held = [q for q in quiet[:quiet.index(mine)] if q.get("granted") and set(q["kinds"]) & set(kinds)]
        if held:
            left = max(1, round((held[0]["until"] - now) / 60))
            reason = f"queued; a quiet window is held by {held[0]['holder']} for {left} more minute{'s' if left != 1 else ''}"
        elif ahead:
            reason = f"queued behind an earlier quiet window ({', '.join(ahead)})"
        elif waiting_on:
            reason = "queued; waiting for " + "; ".join(f"{k}: {', '.join(h)}" for k, h in waiting_on.items())
        else:
            busy = blocked() if callable(blocked) else blocked
            if busy:
                reason = "the owner of this machine is using it: " + ", ".join(busy)
            for k in kinds if not reason else []:
                if resources[k].get("baseline") and not baseline.is_open(root, k):
                    if _live(state.get(k), is_job_alive, now):
                        reason = (f"the shared state of {k} is saved only once its holders from before that was set "
                                  "up have finished")
                    else:
                        error = baseline.save(root, k, resources[k]["baseline"], now, registry)
                        if error:
                            reason = f"the shared state of {k} could not be saved first ({error})"
        if reason:
            if write:
                _save(root, state)
            return dict(ok=False, reason=reason, until=None, waiting_on=waiting_on, ahead=ahead)
        until = now + minutes * 60
        for k in kinds:
            spec = resources[k]
            values = spec.get("values") or []
            entries = _live(state.get(k), is_job_alive, now)      # only this holder's are left
            taken = {e.get("slot") for e in entries}
            for slot in range(1, int(spec.get("slots", 1)) + 1):
                if slot not in taken:
                    entries.append(dict(slot=slot, holder=holder, job=bool(job), t=now,
                                        value=values[slot - 1] if slot <= len(values) else None))
            for e in entries:
                # older bridge code knows only the time-to-live, so it ends a named holder's window too
                e.update(until=until, quiet=True)
                if not job:
                    e["ttl"] = until - e.get("t", now)
            state[k] = entries
            _stop_waiting(state, k, holder)
        mine.update(granted=now, until=until, seen=now)
        _save(root, state)
        return dict(ok=True, reason=None, until=until, kinds=kinds, waiting_on={}, ahead=[])


def quiet_held(root, holder, is_job_alive=lambda job: True, now=None):
    """This holder's granted quiet window, or None."""
    now = time.time() if now is None else now
    return next((q for q in _quiet_live(load(root), is_job_alive, now) if q["holder"] == holder and q.get("granted")), None)


def quiet_snapshot(root, is_job_alive=lambda job: True, now=None):
    """For display: quiet windows held or queued, oldest first, each with dict(holder, kinds,
    minutes, since, granted, until, waiting_on)."""
    now = time.time() if now is None else now
    state = load(root)
    return [dict(holder=q["holder"], kinds=q["kinds"], minutes=q.get("minutes"), since=q.get("since"),
                 granted=q.get("granted"), until=q.get("until"),
                 waiting_on={} if q.get("granted") else _quiet_waiting_on(state, q["kinds"], q["holder"], is_job_alive, now))
            for q in _quiet_live(state, is_job_alive, now)]


def release(root, holder, resource=None):
    """Give back this holder's slots on one resource, or on all of them (its quiet window too);
    resource QUIET gives back its quiet window and the slots that came with it. Returns what was
    freed. Call settle() afterwards so shared state is put back once the last holder has left."""
    freed = []
    with locked(root):
        state = load(root)
        if resource in (None, QUIET):
            requests = state.get(QUIET_KEY) if isinstance(state.get(QUIET_KEY), list) else []
            keep = [q for q in requests if not (isinstance(q, dict) and q.get("holder") == holder)]
            if len(keep) != len(requests):
                state[QUIET_KEY] = keep
                freed.append(QUIET)
        if resource == QUIET:
            for name in [n for n in state if n not in (WAITING, QUIET_KEY)]:
                entries = state.get(name) if isinstance(state.get(name), list) else []
                keep = [e for e in entries if not (isinstance(e, dict) and e.get("holder") == holder and e.get("quiet"))]
                if len(keep) != len(entries):
                    state[name] = keep
                    freed.append(name)
            if freed:
                _save(root, state)
            return freed
        for name in ([resource] if resource else [n for n in state if n not in (WAITING, QUIET_KEY)]):
            entries = state.get(name) if isinstance(state.get(name), list) else []
            # releasing one resource gives back what the holder leased itself; slots that came with its quiet
            # window go back with the window (a script run inside the window may release what it leased)
            keep = [e for e in entries if not (isinstance(e, dict) and e.get("holder") == holder
                                               and not (resource and e.get("quiet")))]
            if len(keep) != len(entries):
                freed.append(name)
                state[name] = keep
        if freed:
            _save(root, state)
    return freed


def settle(root, is_job_alive=lambda job: True, now=None, registry=None):
    """Put saved shared state back for every resource that no longer has a holder. Returns one
    record per restore tried: dict(resource, ok, changed, error, ...). Cheap when nothing is saved."""
    names = baseline.open_names(root)
    if not names:
        return []
    now = time.time() if now is None else now
    done = []
    with locked(root):
        state = load(root)
        for name in names:
            if not _live(state.get(name), is_job_alive, now):
                done.append(dict(baseline.restore(root, name, now, registry), resource=name))
    return done


def snapshot(root, resources, is_job_alive=lambda job: True, now=None):
    """For display: every configured resource with its slot count, holders, who is waiting, and
    its shared state (when it was saved, or how the last restore went)."""
    now = time.time() if now is None else now
    state = load(root)
    rows = []
    for name, spec in resources.items():
        saved, last = baseline.info(root, name) if spec.get("baseline") or baseline.is_open(root, name) else (None, None)
        rows.append(dict(
            name=name, slots=int(spec.get("slots", 1)), rule=spec.get("rule"),
            remote=spec.get("remote"),
            held=[dict(slot=e.get("slot"), holder=e.get("holder"), value=e.get("value"), since=e.get("t"),
                       gib=e.get("gib"), vram_gib=e.get("vram_gib"), granted=e.get("granted"),
                       until=None if e.get("job") else e.get("t", now) + e.get("ttl", DEFAULT_TTL_S))
                  for e in sorted(_live(state.get(name), is_job_alive, now), key=lambda e: e.get("slot", 0))],
            waiting=[dict(holder=h, since=w.get("since"), ask=w.get("ask"))
                     for h, w in sorted(_waiters(state, name, is_job_alive, now).items(),
                                        key=lambda kv: kv[1].get("since", 0))],
            baseline=saved, restored=last))
    return rows
