# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 ChronoRixun
"""The plan board: work that is planned but not started, in the order it should start.

Each card is a piece of planned work: a title, and as much of the brief, the agent, the shared resources it
needs, notes and links (designs, discussions) as is known. Cards wait in order; the owner can reorder or hold
them from the feed's queue page, and a supervisor session from the command line. Nothing here starts a job:
when a slot frees, the bridge tells the card's owner session (a supervisor) that the top card is next, and that
session starts it (`run --card`) or asks the owner about it (`plan ask`). A started card follows its job.

A session card (`--session <name>`) is work a session does itself rather than a relay job: it keeps its place in
the order but is never offered; its session moves it on with `plan start` (working) and `plan done`. Any card can
carry a one-line status ("needs the owner's go", "waiting on the build") that the owner sees without opening it.

State: `plan.json` in the delegate folder, changed only under `plan.lock`; `log` keeps the last changes."""
import contextlib
import json
import os
import re
import secrets
import time
from pathlib import Path

import leases

PLAN_FILE = "plan.json"
LOCK_FILE = "plan.lock"
WAITING = ("planned", "held")
STATES = WAITING + ("working", "done", "started", "dropped")
CARD_ID = re.compile(r"c-\d{8}-\d{6}-[0-9a-f]{4}")
NAME = re.compile(r"[\w.-]{1,64}")
TITLE_CHARS, NOTES_CHARS, TEXT_CHARS, LINK_CHARS, MAX_LINKS, MAX_NEEDS = 120, 8000, 4000, 500, 12, 8
STATUS_CHARS, SESSION_CHARS = 240, 60
NO_NEWS_HOURS = 2       # a working card with no news for this long goes back to waiting by itself
LOG_KEEP = 500
EDITABLE = ("title", "brief", "agent", "cwd", "needs", "notes", "links", "owner", "session", "status", "group",
            "for_owner")
GROUPS = ("next", "later", "ideas")     # a card with no group is in "next"; only "next" cards are offered


def _clean(text, limit):
    """Text from a person or another session: control characters out (newlines and tabs stay), cut to limit."""
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", str(text or "")).strip()
    return text[:limit]


def _one_line(text, limit):
    return " ".join(_clean(text, limit * 2).split())[:limit]


def load(root):
    try:
        data = json.loads((Path(root) / PLAN_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    cards = [c for c in data.get("cards", []) if isinstance(c, dict) and CARD_ID.fullmatch(str(c.get("id", "")))]
    log = [e for e in data.get("log", []) if isinstance(e, dict)]
    return dict(cards=cards, log=log)


def _save(root, data):
    path = Path(root) / PLAN_FILE
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{secrets.token_hex(3)}.tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    for attempt in range(20):       # a reader may hold the file open for a moment on Windows
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            time.sleep(0.1)
    os.replace(tmp, path)


@contextlib.contextmanager
def editing(root):
    """The plan, to change in place; saved when the block ends without an exception."""
    with leases.locked(root, LOCK_FILE):
        data = load(root)
        yield data
        _save(root, data)


def _log(data, card, by, what, now):
    data["log"].append(dict(t=now, card=card["id"], title=card.get("title"), by=by, what=what))
    del data["log"][:-LOG_KEEP]


def waiting(data):
    """Cards not started yet, in order (held ones keep their place)."""
    return [c for c in data["cards"] if c.get("state") in WAITING]


def find(data, ref, by_place=False):
    """A card by its id. ValueError if there is none. Only something that just shows a card may ask by_place, for
    its place among the waiting cards ("2" or "#2"): places move whenever a card leaves the board or is reordered,
    and jobs started "from #3" were once linked to the cards that had just moved up to #3."""
    ref = str(ref or "").strip()
    if re.fullmatch(r"#?\d{1,3}", ref):
        cards = waiting(data)
        n = int(ref.lstrip("#"))
        card = cards[n - 1] if 1 <= n <= len(cards) else None
        if card is None:
            raise ValueError(f"there is no card #{n}: {len(cards)} card{'s' if len(cards) != 1 else ''} waiting")
        if by_place:
            return card
        raise ValueError(f"use the card's id, not its number: numbers change when cards move. #{n} is now "
                         f"{card['id']} ({card.get('title')}); if that is the one you mean, use that id")
    for c in data["cards"]:
        if c["id"] == ref:
            return c
    raise ValueError(f"no such card: {ref}")


def group(card):
    """The card's group: "next" (also for a card with none), "later" or "ideas"."""
    return card.get("group") if card.get("group") in GROUPS else "next"


def place(data, card):
    """1-based place of a waiting card, else None."""
    cards = waiting(data)
    return cards.index(card) + 1 if card in cards else None


def _fields(card, fields):
    for key, value in fields.items():
        if value is None or key not in EDITABLE:
            continue
        if key == "title":
            value = _one_line(value, TITLE_CHARS)
            if not value:
                raise ValueError("a card needs a title")
        elif key in ("brief", "cwd"):
            value = _one_line(value, LINK_CHARS) or None
        elif key in ("agent", "owner"):
            value = str(value).strip() or None
            if value is not None and not NAME.fullmatch(value):
                raise ValueError(f"--{key} takes a short name: letters, digits, '.', '_' and '-'")
        elif key == "needs":
            value = [n.strip() for part in value for n in str(part).split(",") if n.strip()]
            if len(value) > MAX_NEEDS or not all(NAME.fullmatch(n) for n in value):
                raise ValueError("--needs takes resource names: letters, digits, '.', '_' and '-'")
        elif key == "session":
            value = _one_line(value, SESSION_CHARS) or None
        elif key == "status":
            value = _one_line(value, STATUS_CHARS) or None
        elif key == "group":
            value = str(value).strip().lower()
            if value not in GROUPS:
                raise ValueError(f"--group takes one of: {', '.join(GROUPS)}")
            value = None if value == "next" else value
        elif key == "for_owner":
            value = bool(value) or None
        elif key == "notes":
            value = _clean(value, NOTES_CHARS)
        elif key == "links":
            value = [_one_line(v, LINK_CHARS) for v in value if _one_line(v, LINK_CHARS)][:MAX_LINKS]
        card[key] = value


def _owner_time(card, fields, now):
    """When the waits-for-owner mark was set (kept when it is set again), so an old mark looks old."""
    if fields.get("for_owner") is None:
        return
    if card.get("for_owner"):
        card.setdefault("for_owner_at", now)
    else:
        card.pop("for_owner", None)
        card.pop("for_owner_at", None)


def _owner_news(data, card, by, why, now):
    """News on a card ends its waits-for-owner mark: whoever still waits says so again (`--waits-owner`)."""
    if card.pop("for_owner", None):
        card.pop("for_owner_at", None)
        _log(data, card, by, f"no longer waits for the owner ({why})", now)


def add(root, title, by, at=None, now=None, **fields):
    """Add a card at the end of the waiting cards, or at place `at` (1-based). Returns the card."""
    now = time.time() if now is None else now
    card = dict(id=f"c-{time.strftime('%Y%m%d-%H%M%S', time.localtime(now))}-{secrets.token_hex(2)}",
                state="planned", created=now, updated=now, added_by=by, needs=[], links=[], notes="")
    _fields(card, dict(fields, title=title))
    _owner_time(card, fields, now)
    with editing(root) as data:
        data["cards"].append(card)
        if at is not None:
            _move(data, card, at)
        _log(data, card, by, f"added at #{place(data, card)}", now)
    return card


def edit(root, ref, by, now=None, **fields):
    now = time.time() if now is None else now
    with editing(root) as data:
        card = find(data, ref)
        changed = [k for k, v in fields.items() if v is not None and k in EDITABLE]
        if not changed:
            raise ValueError("nothing to change")
        _fields(card, fields)
        _owner_time(card, fields, now)
        card["updated"] = now
        _log(data, card, by, "changed " + ", ".join(changed), now)
        return dict(card)


def _move(data, card, to):
    cards = waiting(data)
    if card not in cards:
        raise ValueError(f"{card['id']} has {card.get('state')}; only waiting cards move")
    to = max(1, min(int(to), len(cards)))
    others = [c for c in cards if c is not card]
    others.insert(to - 1, card)
    rest = iter(others)
    data["cards"] = [next(rest) if c.get("state") in WAITING else c for c in data["cards"]]
    return to


def move(root, ref, to, by, now=None):
    now = time.time() if now is None else now
    with editing(root) as data:
        card = find(data, ref)
        before = place(data, card)
        after = _move(data, card, to)
        if after != before:
            card["updated"] = now
            card.pop("nudged", None)
            for c in waiting(data)[:1]:
                c.pop("nudged", None)       # a new top card is news to its owner
            _log(data, card, by, f"moved from #{before} to #{after}", now)
        return dict(card), after


def hold(root, ref, on, by, now=None):
    now = time.time() if now is None else now
    with editing(root) as data:
        card = find(data, ref)
        if card.get("state") not in WAITING:
            raise ValueError(f"{card['id']} has {card.get('state')}; only waiting cards are held")
        new = "held" if on else "planned"
        if card["state"] != new:
            card.update(state=new, updated=now)
            card.pop("nudged", None)
            _log(data, card, by, "held" if on else "let go", now)
        return dict(card)


def ask(root, ref, text, by, now=None):
    """A question about a card for the owner: shown on the card until answered. The card is not offered
    to its owner session again while the question is open."""
    now = time.time() if now is None else now
    text = _clean(text, TEXT_CHARS)
    if not text:
        raise ValueError("the question is empty")
    with editing(root) as data:
        card = find(data, ref)
        card.update(question=dict(text=text, by=by, t=now), updated=now)
        card.pop("answer", None)
        _log(data, card, by, "asked: " + _one_line(text, 160), now)
        return dict(card)


def answer(root, ref, text, by, now=None):
    now = time.time() if now is None else now
    text = _clean(text, TEXT_CHARS)
    if not text:
        raise ValueError("the answer is empty")
    with editing(root) as data:
        card = find(data, ref)
        if not card.get("question"):
            raise ValueError(f"{card['id']} has no open question")
        card["answer"] = dict(text=text, by=by, t=now, question=card.pop("question")["text"])
        card["updated"] = now
        card.pop("nudged", None)
        _log(data, card, by, "answered: " + _one_line(text, 160), now)
        return dict(card)


def drop(root, ref, by, why="", now=None):
    now = time.time() if now is None else now
    with editing(root) as data:
        card = find(data, ref)
        if card.get("state") == "started":
            raise ValueError(f"{card['id']} has started as {card.get('job')}; cancel the job instead, or if that is "
                             f"not this card's job: plan unlink {card['id']}")
        if card.get("state") in ("done", "dropped"):
            raise ValueError(f"{card['id']} is already {card.get('state')}")
        card.update(state="dropped", updated=now, dropped_why=_one_line(why, 300) or None)
        card.pop("question", None)
        _log(data, card, by, "dropped" + (f": {_one_line(why, 160)}" if why else ""), now)
        return dict(card)


def started(root, ref, job, by, now=None):
    now = time.time() if now is None else now
    with editing(root) as data:
        card = find(data, ref)
        if card.get("state") not in WAITING:
            raise ValueError(f"{card['id']} has {card.get('state')}; only a waiting card starts")
        before = place(data, card)
        card.update(state="started", job=job, started=now, updated=now)
        card.pop("question", None)
        card.pop("nudged", None)
        _log(data, card, by, f"started from #{before} as {job}", now)
        return dict(card)


def set_status(root, ref, text, by, now=None, for_owner=False):
    """Set (or with empty text, clear) a card's one-line status. A new status ends the waits-for-owner mark unless
    for_owner says it still waits (then the mark keeps the time it was first set)."""
    now = time.time() if now is None else now
    text = _one_line(text, STATUS_CHARS)
    with editing(root) as data:
        card = find(data, ref)
        if card.get("state") == "dropped":
            raise ValueError(f"{card['id']} was dropped")
        card.update(status=text or None, status_at=now, updated=now)
        card.pop("moved_back", None)
        _log(data, card, by, f"status: {text}" if text else "status cleared", now)
        if for_owner:
            if not card.get("for_owner"):
                _log(data, card, by, "waits for the owner", now)
            card["for_owner"] = True
            card.setdefault("for_owner_at", now)
        else:
            _owner_news(data, card, by, "new status", now)
        return dict(card)


def pause(root, ref, by, status="", now=None):
    """A working card whose session has stopped for now (for the day, or until something else is done): it waits
    again where it was, with a new status if one is given. Returns the card."""
    now = time.time() if now is None else now
    status = _one_line(status, STATUS_CHARS)
    with editing(root) as data:
        card = find(data, ref)
        if card.get("state") != "working":
            raise ValueError(f"{card['id']} is {card.get('state')}, not working")
        card.pop("started", None)
        card.pop("nudged", None)
        card.update(state="planned", updated=now)
        if status:
            card.update(status=status, status_at=now)
        _log(data, card, by, "paused, waits again" + (f": {status}" if status else ""), now)
        return dict(card)


def runs(card):
    """The slots leased for a card (`lease --card`): [dict(resource, holder, where, since, until)]. A card written
    by the version that kept one run (`run`) is read as a list of that one."""
    found = card.get("runs")
    if isinstance(found, list):
        return [r for r in found if isinstance(r, dict)]
    return [card["run"]] if isinstance(card.get("run"), dict) else []


def _set_runs(card, found):
    card.pop("run", None)
    if found:
        card["runs"] = found
    else:
        card.pop("runs", None)


def live_runs(card, is_live=None):
    """The runs whose slot is held right now (all of them, when is_live is None)."""
    return [r for r in runs(card) if is_live is None or is_live(r.get("resource"), r.get("holder"))]


def no_news(card, now=None, is_live=None):
    """Seconds since a working card last had news (it started, its status changed, or a run on a slot started or
    ended), when that is longer than NO_NEWS_HOURS; else None. A slot held for it right now is news enough.
    is_live(resource, holder) says whether a slot is still held (None: take the card's word for it)."""
    if card.get("state") != "working":
        return None
    if live_runs(card, is_live):
        return None
    now = time.time() if now is None else now
    times = [card.get("started") or 0, card.get("status_at") or 0, (card.get("last_run") or {}).get("until") or 0]
    times += [r.get("since") or 0 for r in runs(card)]
    since = now - max(times)
    return since if since > NO_NEWS_HOURS * 3600 else None


def _clock(t, now):
    """"02:27", or "12-23 02:27" for another day."""
    lt, ln = time.localtime(t), time.localtime(now)
    return time.strftime("%H:%M" if lt[:3] == ln[:3] else "%m-%d %H:%M", lt)


def _places(found):
    """"the main PC (game, build)", or "the main PC (game) and the build PC (second-pc)" for runs on several machines."""
    machines = {}
    for r in found:
        where = str(r.get("where") or "?")
        machine, _, what = where.rpartition(" (")
        machine, what = (machine, what.rstrip(")")) if machine else (where, "")
        if what and what not in machines.setdefault(machine, []):
            machines[machine].append(what)
        machines.setdefault(machine, [])
    return " and ".join(f"{m} ({', '.join(w)})" if w else m for m, w in machines.items())


def auto_line(card, now=None, is_live=None):
    """The card's automatic line, from the slots leased for it (`lease --card`): "running now on the main PC (game, build)
    since 02:27" while ANY of them is held, else "last run on the main PC (build) 02:27 to 03:25"; None without either."""
    now = time.time() if now is None else now
    held = live_runs(card, is_live)
    if held:
        return f"running now on {_places(held)} since {_clock(min(r.get('since') or now for r in held), now)}"
    last = card.get("last_run")
    ended = runs(card)          # no longer held but not yet settled: they ended when their hold ran out, or by now
    if ended:
        latest = max(ended, key=lambda r: min(now, r.get("until") or now))
        last = dict(latest, until=min(now, latest.get("until") or now))
    if last:
        return f"last run on {last.get('where')} {_clock(last.get('since') or now, now)} to {_clock(last.get('until') or now, now)}"
    return None


def link_run(root, ref, resource, holder, where, until=None, now=None):
    """A slot was granted for a card's work (`lease ... --card <id>`): the card's automatic line says it is running.
    Every slot leased for it counts; the same slot asked for again keeps its start. The hand-written status is not
    touched. The history notes only that the card started running, not every lease. Returns the card."""
    now = time.time() if now is None else now
    with editing(root) as data:
        card = find(data, ref)
        if card.get("state") == "dropped":
            raise ValueError(f"{card['id']} was dropped")
        found = runs(card)
        mine = next((r for r in found if r.get("holder") == holder and r.get("resource") == resource), None)
        if mine:
            mine.update(where=where, until=until)
        else:
            if not found:
                _log(data, card, "bridge", f"running on {where}", now)
            found.append(dict(resource=resource, holder=holder, where=where, since=now, until=until))
            _owner_news(data, card, "bridge", f"a slot was taken for it: {where}", now)
        _set_runs(card, found)
        card.pop("moved_back", None)
        return dict(card)


def _end(data, card, gone, keep, now, why=""):
    """Runs `gone` ended (each with its own end time): the latest becomes the card's last run; the history notes it
    only when no run is left."""
    latest = max(gone, key=lambda r: r["until"])
    card["last_run"] = latest
    _set_runs(card, keep)
    if not keep:
        _log(data, card, "bridge", f"stopped running on {_places(gone)}{why}", now)


def end_runs(root, holder, resource=None, now=None):
    """The holder gave its slots back (all of them, or those of one resource): those runs end. Returns how many
    cards changed."""
    now = time.time() if now is None else now
    match = lambda r: r.get("holder") == holder and resource in (None, r.get("resource"))
    if not any(match(r) for c in load(root)["cards"] for r in runs(c)):
        return 0                # nothing to change: do not rewrite the plan
    changed = 0
    with editing(root) as data:
        for card in data["cards"]:
            found = runs(card)
            gone = [dict(r, until=now) for r in found if match(r)]
            if gone:
                _end(data, card, gone, [r for r in found if not match(r)], now)
                changed += 1
    return changed


def settle_runs(root, is_live, now=None):
    """Runs whose slot is no longer held (a named hold that ran out, a job that ended, a runner that restarted) end
    when the hold ran out, or now when that is not known. Returns how many cards changed."""
    now = time.time() if now is None else now
    dead = lambda r: not is_live(r.get("resource"), r.get("holder"))
    if not any(dead(r) for c in load(root)["cards"] for r in runs(c)):
        return 0
    changed = 0
    with editing(root) as data:
        for card in data["cards"]:
            found = runs(card)
            gone = [dict(r, until=min(now, r.get("until") or now)) for r in found if dead(r)]
            if gone:
                _end(data, card, gone, [r for r in found if not dead(r)], now, " (the slot was no longer held)")
                changed += 1
    return changed


def settle_cards(root, job_end, is_live=None, now=None):
    """What the bridge keeps true by itself, so nobody has to remember it:
    - a started card whose job has ended closes: job_end(job) gives when it ended (0 when unknown, e.g. its record
      was pruned) once it may close (it ended and needs no look, or was reviewed), else None;
    - a working card with no news for NO_NEWS_HOURS goes back to waiting, as `plan pause` would, marked moved_back.
    Returns [(card id, title, what)] for what changed; the plan is rewritten only then."""
    now = time.time() if now is None else now

    def change(card):
        if card.get("state") == "started" and card.get("job"):
            ended = job_end(card["job"])
            if ended is not None:
                return "close", ended
        elif no_news(card, now, is_live):
            return "back", no_news(card, now, is_live)
        return None

    if not any(change(c) for c in load(root)["cards"]):
        return []
    done = []
    with editing(root) as data:
        for card in data["cards"]:
            found = change(card)
            if not found:
                continue
            kind, value = found
            if kind == "close":
                at = min(value or card.get("updated") or now, now)
                card.update(state="done", done_at=at, updated=now)
                for key in ("question", "nudged", "for_owner", "for_owner_at"):
                    card.pop(key, None)
                what = f"done: its job {card['job']} has ended"
            else:
                card.pop("started", None)
                card.pop("nudged", None)
                card.update(state="planned", updated=now, moved_back=now)
                what = f"back in the queue: no news for {value / 3600:.0f} h (plan start brings it back)"
            _log(data, card, "bridge", what, now)
            done.append((card["id"], card.get("title"), what))
    return done


def mine(data, session, now=None):
    """A session's open cards (not done or dropped), the longest untouched first: [(card, seconds untouched)]."""
    now = time.time() if now is None else now
    rows = []
    for card in data["cards"]:
        if card.get("session") != session or card.get("state") in ("done", "dropped"):
            continue
        touched = max([card.get("status_at") or 0, card.get("started") or 0, card.get("created") or 0,
                       (card.get("last_run") or {}).get("until") or 0] + [r.get("since") or 0 for r in runs(card)])
        rows.append((card, now - touched))
    return sorted(rows, key=lambda r: -r[1])

def begin(root, ref, by, now=None):
    """A waiting card that its session has started working on (work done by hand, not by a relay job)."""
    now = time.time() if now is None else now
    with editing(root) as data:
        card = find(data, ref)
        if card.get("state") not in WAITING:
            raise ValueError(f"{card['id']} has {card.get('state')}; only a waiting card starts")
        before = place(data, card)
        card.update(state="working", started=now, updated=now)
        card.pop("nudged", None)
        card.pop("moved_back", None)
        _log(data, card, by, f"started from #{before}" + (f" by {card['session']}" if card.get("session") else ""), now)
        return dict(card)


def finish(root, ref, by, note="", now=None, job_ended=None):
    """A waiting or working card whose work is finished: it shows under Done for a while and stays in the history.
    A card started as a relay job follows its job: it closes by itself (settle_cards), or here once its job has
    ended (job_ended(job) says so), never while the job runs."""
    now = time.time() if now is None else now
    with editing(root) as data:
        card = find(data, ref)
        if card.get("state") == "started" and not (job_ended and job_ended(card.get("job"))):
            raise ValueError(f"{card['id']} runs as {card.get('job')}, which has not ended; the card closes by itself "
                             f"when it has, or if that is not this card's job: plan unlink {card['id']}")
        if card.get("state") in ("done", "dropped"):
            raise ValueError(f"{card['id']} is already {card.get('state')}")
        card.update(state="done", done_at=now, updated=now, done_note=_one_line(note, 300) or None)
        for key in ("question", "nudged", "moved_back", "for_owner", "for_owner_at"):
            card.pop(key, None)
        _log(data, card, by, "done" + (f": {_one_line(note, 160)}" if note else ""), now)
        return dict(card)


def unlink(root, ref, by, why="", now=None):
    """Undo a wrong `run --card`: the card forgets the job and waits again where it was. The job is not touched, so
    one that still runs goes on. Returns (card, the job it was linked to)."""
    now = time.time() if now is None else now
    with editing(root) as data:
        card = find(data, ref)
        if card.get("state") != "started":
            raise ValueError(f"{card['id']} is {card.get('state')}, not linked to a job")
        job = card.pop("job", None)
        card.pop("started", None)
        card.pop("nudged", None)
        card.update(state="planned", updated=now)
        _log(data, card, by, f"unlinked from {job}" + (f": {_one_line(why, 160)}" if why else ""), now)
        return dict(card), job


def follow(root, old_job, new_job, by, now=None):
    """The card that follows old_job now follows new_job, a follow-up that continues it (`run --resume`, or the
    automatic resume after a connection error). A card that closed when old_job ended opens again: the work goes on.
    Returns the card, or None when no started or done card follows old_job."""
    now = time.time() if now is None else now
    with editing(root) as data:
        for card in data["cards"]:
            if card.get("state") in ("started", "done") and card.get("job") == old_job:
                reopened = card.get("state") == "done"
                card.update(state="started", job=new_job, updated=now)
                for key in ("done_at", "done_note"):
                    card.pop(key, None)
                _log(data, card, by, f"follows {new_job}, which continues {old_job}" + (" (open again)" if reopened else ""), now)
                return dict(card)
    return None


def check_startable(root, ref):
    """The card `run --card` would start; ValueError if it cannot."""
    card = find(load(root), ref)
    if card.get("state") not in WAITING:
        raise ValueError(f"{card['id']} has {card.get('state')}" + (f" as {card['job']}" if card.get("job") else ""))
    return card


def next_card(data):
    """The card to offer next: the first waiting card that is not held or a session's own. If it has an open question,
    nothing is offered: the order is the owner's, and the card waits for their answer."""
    for card in waiting(data):
        if card.get("state") == "held" or card.get("session") or card.get("group") in ("later", "ideas"):
            continue        # held, a session's own work, or not in the Next group: never offered
        return None if card.get("question") else card
    return None


def mark_nudged(root, card_id, owner, now=None):
    now = time.time() if now is None else now
    with editing(root) as data:
        for card in data["cards"]:
            if card["id"] == card_id:
                card["nudged"] = now
                _log(data, card, "bridge", f"offered to {owner}", now)
