# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 ChronoRixun
"""Messages between sessions on this machine: one agent app (Codex, say) writes to a named Claude Code session.

A session is addressed by the name it waits under (`wait --any --owner <name>`), which is also what wakes it. A
message is a small file in `<delegate folder>/mail/`; being read, being answered and the answer being read are files
of their own beside it, each created once, so no lock is needed and nothing is shown twice.

Names are whatever a sender calls itself: nothing here proves who wrote a message, so the reader is told to treat it
as another agent's words, never as the owner's approval.
"""
import json
import os
import re
import secrets
import time
from pathlib import Path

FOLDER = "mail"
NAME = re.compile(r"[\w.-]{1,64}")
ID = re.compile(r"m-\d{8}-\d{6}-[0-9a-f]{6}")
MAX_CHARS = 20000
LISTEN_FRESH_S = 60             # a waiting session renews its mark every few seconds


def folder(root):
    return Path(root) / FOLDER


def clean(text):
    """The text without control characters (a terminal would act on them), keeping line breaks and tabs."""
    text = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
    return "".join(c for c in text if c in "\n\t" or (ord(c) >= 32 and not 127 <= ord(c) < 160)).strip()


def _checked(text):
    text = clean(text)
    if not text:
        raise ValueError("empty message")
    if len(text) > MAX_CHARS:
        raise ValueError(f"message too long ({len(text)} characters, at most {MAX_CHARS}): put it in a file and send its path")
    return text


def _name(value, what):
    if not NAME.fullmatch(str(value or "")):
        raise ValueError(f"{what} takes a short name: letters, digits, '.', '_' and '-'")
    return str(value)


def _load(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _create(path, data):
    """Write a file that must not exist yet. False when it does."""
    path = Path(path)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{secrets.token_hex(3)}.tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    try:
        os.link(tmp, path)              # fails if the file exists, and never shows a half-written one
        return True
    except FileExistsError:
        return False
    except OSError:                     # a file system without hard links
        try:
            with open(path, "x", encoding="utf-8") as f:
                f.write(json.dumps(data, indent=2))
            return True
        except FileExistsError:
            return False
    finally:
        tmp.unlink()


def send(root, to, sender, text, now=None):
    now = time.time() if now is None else now
    to, sender, text = _name(to, "--to"), _name(sender, "--from"), _checked(text)
    folder(root).mkdir(parents=True, exist_ok=True)
    while True:
        mid = f"m-{time.strftime('%Y%m%d-%H%M%S', time.localtime(now))}-{secrets.token_hex(3)}"
        message = {"id": mid, "to": to, "from": sender, "text": text, "t": now}
        if _create(folder(root) / f"{mid}.json", message):
            return message


def get(root, mid):
    """A message with its state: `read` and `answered` times and `reply`, or None."""
    if not ID.fullmatch(str(mid or "")):
        return None
    message = _load(folder(root) / f"{mid}.json")
    if message is None:
        return None
    reply = _load(folder(root) / f"{mid}.reply.json") or {}
    read = _load(folder(root) / f"{mid}.read.json") or {}
    return dict(message, read=read.get("t"), reply=reply.get("text"), answered=reply.get("t"), replier=reply.get("from"))


def messages(root, to=None, sender=None):
    """Every message, oldest first, narrowed to a receiver or a sender."""
    return [m for m in (get(root, i) for i in _ids(root))
            if m and to in (None, m.get("to")) and sender in (None, m.get("from"))]


def _ids(root, having=None, lacking=None):
    """Message ids, oldest first, by which state file they have; from one folder listing, since waits poll this."""
    try:
        names = set(os.listdir(folder(root)))
    except OSError:
        return []
    ids = sorted(n.removesuffix(".json") for n in names if n.endswith(".json") and ID.fullmatch(n.removesuffix(".json")))
    return [i for i in ids if (having is None or f"{i}.{having}.json" in names) and f"{i}.{lacking}.json" not in names]


def unread(root):
    """Every message nobody has been shown yet."""
    return [m for m in (get(root, i) for i in _ids(root, lacking="read")) if m]


def take_unread(root, name):
    """The messages for `name` nobody has been shown yet, marked as read: each is handed out once."""
    return [m for m in unread(root)
            if m.get("to") == name and _create(folder(root) / f"{m['id']}.read.json", {"t": time.time()})]


def retire(root, mid, why):
    """Mark a message read without anyone being shown it (it was replaced by a newer one). False if it was read."""
    return _create(folder(root) / f"{mid}.read.json", {"t": time.time(), "retired": str(why)[:200]})


def take_replies(root, name):
    """Answers to `name`'s own messages that it has not been shown yet, marked as shown."""
    answered = (get(root, i) for i in _ids(root, having="reply", lacking="reply-read"))
    return [m for m in answered if m and m.get("from") == name and m["reply"] is not None and reply_shown(root, m["id"])]


def reply_shown(root, mid):
    """Mark a reply as shown. False when it already was."""
    return _create(folder(root) / f"{mid}.reply-read.json", {"t": time.time()})


def reply(root, mid, sender, text):
    message = get(root, mid)
    if message is None:
        raise ValueError(f"no message {mid}")
    if not _create(folder(root) / f"{mid}.reply.json", {"from": sender, "text": _checked(text), "t": time.time()}):
        raise ValueError(f"{mid} already has a reply; send a new message instead: message --to {message['from']}")
    return message


# ---------------------------------------------------------------- who is listening

def _mark(root, name):
    return folder(root) / f"listening-{name}-{os.getpid()}.flag"


def listen(root, name):
    """Note that this process is waiting for mail to `name`. Waiting works without the note, so it never raises."""
    try:
        folder(root).mkdir(parents=True, exist_ok=True)
        _mark(root, name).touch()
    except OSError:
        pass


def stop_listening(root, name):
    try:
        _mark(root, name).unlink(missing_ok=True)
    except OSError:
        pass


def listeners(root, now=None):
    """The names some process is waiting for mail under right now."""
    now = time.time() if now is None else now
    names = set()
    for path in folder(root).glob("listening-*.flag"):
        try:
            fresh = now - path.stat().st_mtime < LISTEN_FRESH_S
        except OSError:
            continue
        if fresh:
            names.add(path.stem.removeprefix("listening-").rpartition("-")[0])
    return names
