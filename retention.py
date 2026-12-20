# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 ChronoRixun
"""Pruning old job folders: which finished jobs go, which stay whole, and which keep their record but lose
the temp folder their worker filled.

A finished job older than the retention period is deleted unless something still needs it:
  - it is marked to keep (`keep.flag`, written by `delegate.py keep`);
  - a git repository or worktree sits inside it (commits there may exist nowhere else);
  - a newer job that is kept resumes it, directly or along a chain (its record says which session to resume);
  - a note names it (a .md or .txt file under one of the configured note folders).
The last two keep the job's record (prompt, result, events) but empty its temp folder, unless a note points
into that temp folder, which keeps the job whole. Jobs that have not finished, or finished within the
retention period, are never touched."""
import glob
import json
import os
import re
import shutil
import stat
import sys
import time
from pathlib import Path

# What may hold a job id: the id runs on into other characters often enough ("<id>-notes.md", "<id>."), so
# candidates() tries each place the id could end and plan() keeps only real job names.
TOKEN = re.compile(r"20\d{6}-\d{6}-[a-z0-9.-]+")
INTO_TMP = re.compile(r"(20\d{6}-\d{6}-[a-z0-9.-]+)[\\/]+tmp(?![0-9A-Za-z_.-])")
_END = re.compile(r"-[0-9a-f]{4}(?![0-9a-z])")
NOTE_SUFFIXES = {".md", ".txt"}
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", ".test-tmp"}
NOTE_MAX_BYTES = 4 * 1024 * 1024
# Notes sit at most three folders below the top of a note folder; deeper down are mostly copies (worktrees, archived runs), and
# walking every one of millions of files would take the daily prune an hour.
NOTE_MAX_DEPTH = 3
KEEP_FLAG = "keep.flag"
TEMP_DIR = "tmp"
LOCK_STALE_S = 4 * 3600


def is_link(path):
    """A symbolic link or (Windows) junction: never walked into, never deleted through."""
    path = os.fspath(path)
    return os.path.islink(path) or bool(getattr(os.path, "isjunction", lambda _p: False)(path))


def _walk(top):
    for root, dirs, files in os.walk(top):
        dirs[:] = [d for d in dirs if not is_link(os.path.join(root, d))]
        yield root, dirs, files


def folder_size(path):
    total = 0
    for root, _dirs, files in _walk(path):
        for name in files:
            try:
                total += os.lstat(os.path.join(root, name)).st_size
            except OSError:
                pass
    return total


def has_git(path):
    """True when a git repository (.git folder) or worktree (.git file) sits anywhere inside."""
    for _root, dirs, files in _walk(path):
        if ".git" in dirs or ".git" in files:
            return True
    return False


def rmtree(path):
    """Delete a folder that is not a link, clearing read-only flags (git object files have them) on the way.
    Links inside are removed without touching what they point to."""
    def retry(func, target, _exc):
        try:
            os.chmod(target, stat.S_IWRITE)
        except OSError:
            pass
        func(target)
    if is_link(path):
        raise ValueError(f"{path} is a link; not deleting through it")
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=retry)
    else:
        shutil.rmtree(path, onerror=retry)


def note_refs(folders, skip=()):
    """(job ids named, job ids whose temp folder is pointed into) in the .md and .txt files in folders. Each
    entry is a folder, a note file, or a wildcard of either ("~/projects/*/notes", "~/projects/*/*.md");
    a folder is read at most NOTE_MAX_DEPTH folders down."""
    named, into_tmp = set(), set()
    skip = {os.path.normcase(os.path.abspath(s)) for s in skip}
    outside = lambda p: os.path.normcase(os.path.abspath(p)) not in skip and not is_link(p)
    tops, notes = [], []
    for pattern in folders:
        pattern = os.path.expanduser(pattern)
        for top in (sorted(glob.glob(pattern)) if glob.has_magic(pattern) else [pattern]):
            if os.path.isdir(top) and outside(top):
                tops.append(top)
            elif os.path.isfile(top) and outside(top):
                notes.append(top)
    for top in tops:
        for root, dirs, files in _walk(top):
            rel = os.path.relpath(root, top)
            depth = 0 if rel == os.curdir else len(Path(rel).parts)
            dirs[:] = [] if depth >= NOTE_MAX_DEPTH else [
                d for d in dirs if d not in SKIP_DIRS and outside(os.path.join(root, d))]
            notes.extend(os.path.join(root, name) for name in files)
    for full in notes:
        if os.path.splitext(full)[1].lower() not in NOTE_SUFFIXES:
            continue
        try:
            if os.path.getsize(full) > NOTE_MAX_BYTES:
                continue
            with open(full, "rb") as f:
                data = f.read()
        except OSError:
            continue
        text = data.decode("utf-8", "ignore")
        for token in TOKEN.findall(text):
            named.update(candidates(token))
        into_tmp.update(INTO_TMP.findall(text))
    return named, into_tmp


def candidates(token):
    """Every job id a token could hold: it ends after "-" and four hex digits."""
    return {token[:m.end()] for m in _END.finditer(token, 16)}


def _load(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def finished_at(jd, st, meta):
    if isinstance(st.get("finished"), (int, float)):
        return st["finished"]
    try:
        return (Path(jd) / "status.json").stat().st_mtime
    except OSError:
        return meta.get("created") if isinstance(meta.get("created"), (int, float)) else 0


def plan(jobs_root, days, status, terminal, named=(), into_tmp=(), now=None):
    """One row per job folder: dict(job, action, reason), action being "delete", "empty-tmp" or "keep".
    status(job_folder) gives the job's effective state (a running job whose runner died reads as lost)."""
    now = time.time() if now is None else now
    jobs_root = Path(jobs_root)
    if not jobs_root.is_dir():
        return []
    folders = sorted(p for p in jobs_root.iterdir() if p.is_dir() and not is_link(p))
    metas, recent, rows = {}, {}, []
    for jd in folders:
        meta = _load(jd / "meta.json")
        st = status(jd) or {}
        metas[jd.name] = meta
        if st.get("state") not in terminal:
            recent[jd.name] = "not finished"
        elif now - finished_at(jd, st, meta) < days * 86400:
            recent[jd.name] = f"finished within {days:g} days"
    pinned = {jd.name for jd in folders if (jd / KEEP_FLAG).exists()}
    resumed, todo = set(), [metas[j].get("resume_job") for j in set(recent) | pinned]
    while todo:
        j = todo.pop()
        if not isinstance(j, str) or j in resumed or j not in metas:
            continue
        resumed.add(j)
        todo.append(metas[j].get("resume_job"))
    named, into_tmp = set(named), set(into_tmp)
    for jd in folders:
        name = jd.name
        if name in recent:
            row = ("keep", recent[name])
        elif name in pinned:
            row = ("keep", "marked to keep")
        elif name in into_tmp:
            row = ("keep", "a note points into its temp folder")
        elif has_git(jd):
            row = ("keep", "a git repository inside")
        elif name in resumed or name in named:
            why = "resumed by a newer job" if name in resumed else "named in a note"
            row = ("empty-tmp", why) if (jd / TEMP_DIR).is_dir() and not is_link(jd / TEMP_DIR) else ("keep", why)
        else:
            row = ("delete", f"finished more than {days:g} days ago")
        rows.append(dict(job=name, action=row[0], reason=row[1]))
    return rows


def acquire_lock(path):
    """Create the lock file, replacing one left by a prune that died hours ago. False if another prune runs."""
    path = Path(path)
    for _ in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            return True
        except FileExistsError:
            try:
                if time.time() - path.stat().st_mtime < LOCK_STALE_S:
                    return False
                path.unlink()
            except OSError:
                return False
    return False


def apply(rows, jobs_root, trash, log_path, status, terminal, clean_temp):
    """Carry out a plan. Each job is checked again just before it is touched; a deleted job's folder is first
    moved into `trash` so an interrupted prune never leaves half a job behind on the board. Returns
    dict(deleted, emptied, bytes, skipped=[(job, why)]) and appends one line per job to log_path."""
    jobs_root, trash = Path(jobs_root), Path(trash)
    done = dict(deleted=0, emptied=0, bytes=0, skipped=[])
    finish_trash(trash)

    def log(**entry):
        try:
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(dict(t=round(time.time()), **entry)) + "\n")
        except OSError:
            pass

    for row in rows:
        if row["action"] == "keep":
            continue
        jd = jobs_root / row["job"]
        try:
            if not jd.is_dir() or is_link(jd) or jd.resolve().parent != jobs_root.resolve():
                raise ValueError("not a plain job folder")
            if (status(jd) or {}).get("state") not in terminal:
                raise ValueError("it is running again")
            if (jd / KEEP_FLAG).exists():
                raise ValueError("it was marked to keep")
            if row["action"] == "delete":
                if has_git(jd):
                    raise ValueError("a git repository inside")
                size = folder_size(jd)
                trash.mkdir(parents=True, exist_ok=True)
                target = trash / row["job"]
                try:
                    os.replace(jd, target)
                except OSError:
                    target = jd               # another volume, or the folder is open: delete it where it is
                rmtree(target)
                done["deleted"] += 1
            else:
                if has_git(jd / TEMP_DIR):
                    raise ValueError("a git repository inside its temp folder")
                _files, size = clean_temp(jd)
                done["emptied"] += 1
            done["bytes"] += size
            log(job=row["job"], action=row["action"], reason=row["reason"], bytes=size)
        except (ValueError, OSError) as e:
            done["skipped"].append((row["job"], str(e)))
            log(job=row["job"], action="skipped", reason=str(e))
    return done


def finish_trash(trash):
    """Delete what an interrupted prune left in the trash folder."""
    trash = Path(trash)
    if not trash.is_dir() or is_link(trash):
        return
    for p in trash.iterdir():
        try:
            if is_link(p):
                p.unlink() if not p.is_dir() else os.rmdir(p)
            elif p.is_dir():
                rmtree(p)
            else:
                p.unlink()
        except (OSError, ValueError):
            pass
