# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 ChronoRixun
"""A fixed shape for a worker's result, and cheap checks of what it claims.

A worker ends its final report with one fenced block:

    ```result
    {"verdict": "pass", "summary": "...", "commits": [{"repo": "/abs/repo", "branch": "fix/x", "head": "<sha>"}],
     "files": ["/abs/path"], "checks": [{"name": "unit tests", "result": "pass", "detail": "214 passed"}],
     "evidence": [{"path": "/abs/shot.png", "shows": "4K borderless menu", "width": 3840, "height": 2160}],
     "open": ["..."], "cleanup": ["..."], "owner": ["..."]}
    ```

The checks here only catch what a machine can see without judgement: a commit that does not
exist, a branch that points elsewhere, uncommitted work, a missing or stale evidence file, an image
that is not the size it is said to be, a "pass" beside a failed check. They cannot tell whether a
screenshot shows the right window or whether a test was honest; a clean check list is not proof.
"""
import json
import os
import posixpath
import re
import shlex
import struct
import subprocess
import tempfile

import capture

# what an evidence entry may say about a screenshot beyond its size; checked against its capture record
CAPTURE_CLAIMS = ("process", "window", "borderless", "fullscreen")
VERDICTS = ("pass", "fail", "partial", "blocked")
CHECK_RESULTS = ("pass", "fail", "skip", "expected-fail")
# A check that is meant to fail and did, such as a new test run against the old code to prove it
# catches the bug (a red test). Workers write it in several ways; all mean the same.
_EXPECTED_FAIL = {"expected-fail", "expected_fail", "expected fail", "xfail", "red", "red-test", "red test"}


def check_result(c):
    """A check's result, with the spellings of an expected failure folded into one."""
    r = str(c.get("result", "")).strip().lower() if isinstance(c, dict) else ""
    return "expected-fail" if r in _EXPECTED_FAIL else r
LISTS = ("commits", "files", "checks", "evidence", "open", "cleanup", "owner")
_BLOCK = re.compile(r"```(?:result|json)[ \t]*\r?\n(.*?)\r?\n[ \t]*```", re.S)

RULES = ("End your final report with one fenced block exactly like this (a line with ```result, the JSON, "
         "a line with ```), filled in truthfully. It is read by a program and its claims are checked, so "
         "use absolute paths and leave out any key you have nothing for:\n"
         "```result\n"
         '{"verdict": "pass | fail | partial | blocked",\n'
         ' "summary": "one sentence",\n'
         ' "commits": [{"repo": "<absolute repo path>", "branch": "<branch>", "head": "<full commit hash>"}],\n'
         ' "files": ["<absolute path of each file you created or changed and did not commit>"],\n'
         ' "checks": [{"name": "<gate or test>", "result": "pass | fail | skip | expected-fail", "detail": "<numbers>"}],\n'
         ' "evidence": [{"path": "<absolute path of a file, not a folder>", "shows": "<what it proves>", "width": 0, "height": 0}],\n'
         ' "open": ["<what is not done or not verified>"],\n'
         ' "cleanup": ["<what you removed, stopped or restored>"],\n'
         ' "owner": ["<what only the owner can do or decide>"]}\n'
         "```\n"
         "Use expected-fail for a check that is meant to fail and did, such as a new test run against the "
         "old code to prove it catches the bug, and say in detail what the failure proves. "
         "verdict is pass only if everything asked for is done and every other check passed. Give width and "
         "height only for images, as the real pixel size of the file. For a screenshot of a program's window, "
         'also give "process": "<its .exe name>" (and "borderless": true if that is the claim); those are '
         "compared with the record written by the capture command, so take such screenshots with it and do "
         "not crop or edit them afterwards.")


def extract(text):
    """(data, error) from a final report: the last fenced result block that has a verdict."""
    blocks = _BLOCK.findall(text or "")
    if not blocks:
        return None, "no result block"
    error = "no result block with a verdict"
    for raw in reversed(blocks):
        try:
            data = json.loads(raw)
        except ValueError as e:
            error = f"result block is not valid JSON ({e})"
            continue
        if isinstance(data, dict) and "verdict" in data:
            return data, None
    return None, error


def image_size(path):
    """(width, height) of a PNG, JPEG, GIF or BMP file from its header, else None."""
    try:
        with open(path, "rb") as f:
            head = f.read(32)
            if head[:8] == b"\x89PNG\r\n\x1a\n" and head[12:16] == b"IHDR":
                return struct.unpack(">II", head[16:24])
            if head[:6] in (b"GIF87a", b"GIF89a"):
                return struct.unpack("<HH", head[6:10])
            if head[:2] == b"BM":
                w, h = struct.unpack("<ii", head[18:26])
                return w, abs(h)
            if head[:2] == b"\xff\xd8":
                f.seek(2)
                while True:
                    marker = f.read(4)
                    if len(marker) < 4 or marker[0] != 0xFF:
                        return None
                    kind, length = marker[1], struct.unpack(">H", marker[2:4])[0]
                    if 0xC0 <= kind <= 0xCF and kind not in (0xC4, 0xC8, 0xCC):
                        h, w = struct.unpack(">HH", f.read(5)[1:5])
                        return w, h
                    f.seek(length - 2, os.SEEK_CUR)
    except (OSError, struct.error):
        pass
    return None


def _git(repo, *args):
    """(exit code, output) of a read-only git command; (None, reason) if it could not run."""
    try:
        p = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=20,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return p.returncode, (p.stdout or p.stderr).strip()
    except (OSError, subprocess.SubprocessError) as e:
        return None, str(e)


def _items(data, key):
    value = data.get(key)
    return value if isinstance(value, list) else []


_ATTRIBUTION = re.compile(r"^\s*(?:co-authored-by\s*:|.{0,4}\s*generated (?:with|by)\b)", re.I)


def attributed_commits(repo, head, started=None, git=_git):
    """[(sha, line)] for commits up to `head` made since `started` (else `head` alone) whose message credits a
    co-author or a tool: the owner's rule is that commits carry no attribution lines."""
    args = ["log", "--format=%H%x00%B%x1e", "-n", "50"]
    if started:
        args.append(f"--since=@{int(started) - 60}")
    else:
        args = ["log", "--format=%H%x00%B%x1e", "-n", "1"]
    rc, text = git(repo, *args, head)
    if rc != 0 or not text:
        return []
    found = []
    for record in text.split("\x1e"):
        sha, _, body = record.strip().partition("\x00")
        line = next((l.strip() for l in body.splitlines() if _ATTRIBUTION.match(l)), None)
        if sha and line:
            found.append((sha, line[:120]))
    return found


def verify(data, started=None, git=_git):
    """Findings for a result block: a list of dict(ok, text). Reads files and runs read-only git."""
    found = []

    def note(ok, text):
        found.append(dict(ok=bool(ok), text=text))

    verdict = data.get("verdict")
    if verdict not in VERDICTS:
        note(False, f"verdict {verdict!r} is not one of {', '.join(VERDICTS)}")
    for key in LISTS:
        if key in data and not isinstance(data[key], list):
            note(False, f"{key} is not a list")
    failed = [c.get("name", "?") for c in _items(data, "checks") if check_result(c) == "fail"]
    odd = [c for c in _items(data, "checks") if check_result(c) not in CHECK_RESULTS]
    if odd:
        note(False, f"{len(odd)} check(s) have no pass/fail/skip result")
    if verdict == "pass" and failed:
        note(False, "verdict is pass but these checks failed: " + ", ".join(map(str, failed)))
    if verdict == "pass" and _items(data, "open"):
        note(False, f"verdict is pass but {len(_items(data, 'open'))} item(s) are listed as open")

    for c in _items(data, "commits"):
        if not isinstance(c, dict) or not c.get("repo") or not c.get("head"):
            note(False, "a commit entry lacks repo or head")
            continue
        repo, head, branch = str(c["repo"]), str(c["head"]), c.get("branch")
        if not os.path.isdir(repo):
            note(False, f"repo not found: {repo}")
            continue
        rc, _ = git(repo, "cat-file", "-e", head + "^{commit}")
        if rc is None:
            note(False, f"could not run git in {repo}")
            continue
        note(rc == 0, f"commit {head[:10]} {'exists' if rc == 0 else 'does NOT exist'} in {repo}")
        if rc == 0:
            credited = attributed_commits(repo, head, started, git)
            if credited:
                sha, line = credited[0]
                note(False, f"{len(credited)} commit(s) credit someone besides the owner, e.g. {sha[:10]}: \"{line}\"; "
                            "commits must carry no Co-Authored-By or Generated-with lines (amend before any push)")
        if rc == 0 and branch:
            rc2, tip = git(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}")
            if rc2 != 0:
                note(False, f"branch {branch} does not exist in {repo}")
            else:
                same = tip.startswith(head) or head.startswith(tip)
                note(same, f"branch {branch} {'is at' if same else 'is NOT at'} {head[:10]}"
                           + ("" if same else f" (it is at {tip[:10]})"))
        rc3, dirty = git(repo, "status", "--porcelain", "--untracked-files=no")
        if rc3 == 0:
            n = len([l for l in dirty.splitlines() if l.strip()])
            note(n == 0, f"{repo} has {n} uncommitted change(s)" if n else f"{repo} has no uncommitted changes")

    def check_file(path, label):
        path = str(path)
        try:
            st = os.stat(path)
        except OSError:
            note(False, f"{label} not found: {path}")
            return False
        if os.path.isdir(path):
            # a folder proves nothing by itself; say so without calling it a problem
            note(True, f"{label} is a folder, so only its existence was checked: {path}")
            return False
        if os.path.isfile(path) and st.st_size == 0:
            note(False, f"{label} is empty: {path}")
            return False
        if started and st.st_mtime < started - 60:
            note(False, f"{label} is older than this job: {path}")
            return True
        note(True, f"{label} exists: {path}")
        return True

    for path in _items(data, "files"):
        check_file(path, "file")
    for e in _items(data, "evidence"):
        if not isinstance(e, dict) or not e.get("path"):
            note(False, "an evidence entry has no path")
            continue
        if not check_file(e["path"], "evidence"):
            continue
        w, h = e.get("width"), e.get("height")
        size = image_size(str(e["path"]))
        if w and h:
            if size is None:
                note(False, f"evidence is not a readable image: {e['path']}")
            else:
                note(tuple(size) == (w, h), f"image is {size[0]}x{size[1]}"
                     + ("" if tuple(size) == (w, h) else f", NOT the claimed {w}x{h}") + f": {e['path']}")
        if size is None:
            continue
        # a screenshot taken with `delegate.py capture` carries a record of what it was of
        rec = capture.load_record(str(e["path"]))
        claims = [k for k in CAPTURE_CLAIMS if e.get(k) is not None]
        if rec is not None:
            for ok, text in capture.check(e, str(e["path"]), rec):
                found.append(dict(ok=ok, text=text, capture=True))
        elif claims:
            note(False, f"no capture record, so the claimed {', '.join(claims)} cannot be checked "
                        f"(take the screenshot with `delegate.py capture`): {e['path']}")
    return found


GUARD_RULES = [
    dict(pattern=r"\b(?:pip3?|python3? -m pip|uv pip) install\b|\bnpm (?:install|i|add) (?:-g|--global)\b|"
                 r"\b(?:winget|choco|scoop|apt|apt-get|brew|dnf|pacman) (?:install|-S)\b",
         text="installed software"),
    # `git stash push` only shelves local changes, so a "push" after "stash" in the same command does not count
    dict(pattern=r"\bgit\b(?:(?!\bstash\b)[^;|&\n])*\bpush\b|\bgh (?:release|pr|issue|repo) (?:create|comment|merge|edit|delete)\b",
         text="ran a command that publishes outside this machine"),
]
_GUARD_COMMAND = re.compile(r"^\S+\s+(?:command \(exit -?\d+\):|tool \w+:)\s*(.*)$")
_GUARD_FILES = re.compile(r"^\S+\s+files changed:\s*(.*)$")


def guard(mode, activity_lines, extra_rules=()):
    """Findings for things in a job's activity log that usually need the owner's say-so: software
    installs, commands that publish, file changes in a read-only job. It reads what the worker
    ran after the fact and cannot stop anything; a brief may have allowed it, so each finding says
    to check."""
    rules = []
    for rule in list(GUARD_RULES) + list(extra_rules):
        try:
            rules.append((re.compile(rule["pattern"], re.I), rule["text"]))
        except re.error:
            continue
    hits, changed = {}, []
    for line in activity_lines:
        m = _GUARD_COMMAND.match(line)
        if m:
            for pattern, text in rules:
                if pattern.search(m.group(1)):
                    count, example = hits.get(text, (0, m.group(1)))
                    hits[text] = (count + 1, example)
            continue
        m = _GUARD_FILES.match(line)
        if m and mode == "read":
            changed.append(m.group(1))
    found = [dict(ok=False, text=f"GUARD: {text} ({n}x), e.g. `{' '.join(example.split())[:140]}`; check the brief allowed it")
             for text, (n, example) in hits.items()]
    if changed:
        found.append(dict(ok=False, text=f"GUARD: changed files in a read-only job ({len(changed)}x), e.g. {changed[0][:140]}"))
    return found


# ---------------------------------------------------------------- writes outside the job's folders
#
# A worker without a sandbox (Kimi, and the Nous models that run in it) is only told where it may
# write. After the job, its tool calls are read back: a file tool or a shell command that wrote or
# deleted outside the working directory, the --add-dir folders and the job's own delegate folders
# is flagged. File tools give exact paths. Shell commands are read by rule of thumb: absolute
# paths that follow a deleting, writing, moving or copying command, a redirect, or `git -C`;
# relative paths and paths built by a script are not seen.

_FILE_TOOL = re.compile(r"write|edit|replace|delete|remove|create|patch|move|rename|mkdir|append|insert", re.I)
_SHELL_TOOL = re.compile(r"bash|shell|powershell|pwsh|cmd|terminal|exec", re.I)
_PATH_KEYS = ("path", "file_path", "filepath", "filename", "notebook_path", "target", "target_path", "destination",
              "dest", "new_path", "old_path", "source_path")
_ABS = r"(?:[A-Za-z]:[\\/]|/|~[\\/]|\$HOME[\\/]|\$env:\w+[\\/]|%\w+%[\\/])"
_ANY_PATH = re.compile(rf"\"({_ABS}[^\"]*)\"|'({_ABS}[^']*)'|(?<![\w\"'=:.\\/-])({_ABS}[^\s\"'<>|;&)(,]*)")
_SEGMENT = re.compile(r"&&|\|\||[;\n|]")
_DELETES = re.compile(r"(?<![\w.-])(?:rm|rmdir|del|erase|rd|unlink|shred|truncate|Remove-Item|ri|Clear-Content)(?![\w.-])", re.I)
_WRITES = re.compile(r"(?<![\w.-])(?:tee|touch|mkdir|md|ln|Set-Content|Add-Content|Out-File|New-Item|ni|Expand-Archive|"
                     r"sed\s+-i\S*)(?![\w.-])", re.I)
_MOVES = re.compile(r"(?<![\w.-])(?:mv|move|ren|rename|Move-Item|Rename-Item)(?![\w.-])|shutil\.move|os\.(?:rename|replace)", re.I)
_COPIES = re.compile(r"(?<![\w.-])(?:cp|copy|xcopy|robocopy|rsync|Copy-Item)(?![\w.-])", re.I)
_CODE_COPY = re.compile(r"shutil\.copy\w*\(([^()]*)\)")
_CODE = re.compile(r"os\.(?:remove|unlink|rmdir|removedirs|makedirs|mkdir)\b|shutil\.rmtree|\.write_text\(|\.write_bytes\(|"
                   r"\.unlink\(|\.rmdir\(|\.mkdir\(|\.touch\(|open\([^()]*,\s*['\"][wax][bt+]*['\"]|"
                   r"\[(?:System\.)?IO\.File\]::(?:Write|Delete|Append)", re.I)
_REDIRECT = re.compile(r"(?<![0-9&>])>>?\s*(?:\"([^\"]+)\"|'([^']+)'|([^\s\"'<>|;&)]+))")
_GIT_C = re.compile(r"\bgit\b[^;|&\n]*?\s-C\s+(?:\"([^\"]+)\"|'([^']+)'|(\S+))[^;|&\n]*?\s(?:commit|checkout|switch|reset|clean|"
                    r"merge|rebase|pull|add|rm|mv|apply|am|cherry-pick|restore|revert|init|stash(?!\s+(?:list|show))|"
                    r"worktree\s+(?:add|remove|move|prune)|branch\s+-[dDmMcCf]|tag\s+-[adf])\b")
_OWN_TOOL = re.compile(r"delegate\.py\\?[\"']?\s+(?:save|capture)\s+(?:\"([^\"]+)\"|'([^']+)'|(\S+))")
_DESTINATION = re.compile(r"-Destination\s+(?:\"([^\"]+)\"|'([^']+)'|(\S+))", re.I)
_SCRATCH = ("/tmp", "/var/tmp", "/dev", "/proc")


def _first(match):
    return next((g for g in match.groups() if g), "") if match else ""


def shell_targets(command):
    """The paths a shell command line seems to write or delete (absolute ones only; a guess)."""
    found = []
    for seg in _SEGMENT.split(str(command or "")):
        found += [_first(m) for m in _REDIRECT.finditer(seg)]
        found += [_first(m) for m in _GIT_C.finditer(seg)]
        found += [_first(m) for m in _OWN_TOOL.finditer(seg)]
        paths = [_first(m) for m in _ANY_PATH.finditer(seg)]
        if not paths:
            continue
        if _DELETES.search(seg) or _WRITES.search(seg) or _MOVES.search(seg) or _CODE.search(seg):
            found += paths
        elif _CODE_COPY.search(seg):
            # shutil.copy(source, destination): only a destination written out in full is seen
            for m in _CODE_COPY.finditer(seg):
                found += [_first(p) for p in _ANY_PATH.finditer(m.group(1).partition(",")[2])]
        elif _COPIES.search(seg):
            # only the place copied to is written: -Destination, else the last word
            named = _first(_DESTINATION.search(seg))
            last = seg.split()[-1].strip("\"'") if seg.split() else ""
            found += [p for p in paths if p == (named or last) or (not named and seg.rstrip().rstrip("\"'").endswith(p))]
    return [p for p in found if re.match(_ABS, p)]


def _place(path, cwd, home):
    """A path as written by a worker, made absolute and comparable; None if that cannot be done."""
    p = str(path or "").strip().strip("\"'")
    if not p:
        return None
    for name, value in (("~", home), ("$HOME", home), ("$env:USERPROFILE", home), ("%USERPROFILE%", home),
                        ("$env:TEMP", tempfile.gettempdir()), ("%TEMP%", tempfile.gettempdir()),
                        ("$env:TMP", tempfile.gettempdir()), ("%TMP%", tempfile.gettempdir())):
        if p.lower().startswith(name.lower()) and p[len(name):len(name) + 1] in ("", "/", "\\"):
            p = str(value) + p[len(name):]
            break
    p = p.replace("\\", "/")
    if "$" in p or "%" in p or "`" in p or "*" in p:
        return None                         # a variable or pattern we cannot resolve
    # WSL (/mnt/d/...) and Git Bash (/d/...) spellings of a drive
    m = re.match(r"/mnt/([A-Za-z])(/.*|$)", p) or (os.name == "nt" and re.match(r"/([A-Za-z])(/.*)", p))
    if m:
        p = f"{m.group(1)}:{m.group(2) or '/'}"
    elif p.startswith("/") and os.name == "nt":
        return None                         # a command switch (/q) or a path inside the shell's own world (/tmp, /usr)
    if not re.match(r"[A-Za-z]:/|/", p):
        p = str(cwd).replace("\\", "/").rstrip("/") + "/" + p
    drive = re.match(r"[A-Za-z]:", p)
    p = posixpath.normpath(p[2:] if drive else p)
    return ((drive.group(0) if drive else "") + p).casefold() if drive or os.name == "nt" else p


def outside_writes(events, *, cwd, allowed=(), home=None, cwd_writable=True):
    """Findings for an unsandboxed worker's writes and deletes outside what its job may change.
    `events` are the lines of its event stream (assistant messages with tool calls); `allowed`
    are extra folders (--add-dir and the job's own delegate folders). With `cwd_writable=False`
    (a read-only job) the working directory itself is not a place it may write either."""
    home = home or os.path.expanduser("~")
    roots = [r for r in (_place(a, cwd, home) for a in [*allowed, tempfile.gettempdir()]) if r]
    if cwd_writable:
        roots.append(_place(cwd, cwd, home))
    inside = lambda p, where: any(p == r or p.startswith(r.rstrip("/") + "/") for r in where)
    outside = {}
    for line in events:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        for call in (event.get("tool_calls") or []) if isinstance(event, dict) else []:
            fn = call.get("function") or {} if isinstance(call, dict) else {}
            name, raw = str(fn.get("name") or ""), fn.get("arguments")
            try:
                args = json.loads(raw) if isinstance(raw, str) else raw
            except ValueError:
                args = None
            args = args if isinstance(args, dict) else {}
            if _SHELL_TOOL.search(name):
                targets = shell_targets(args.get("command") or args.get("cmd") or "")
                how = " ".join(str(args.get("command") or args.get("cmd") or "").split())[:100]
            elif _FILE_TOOL.search(name):
                targets = [args[k] for k in _PATH_KEYS if isinstance(args.get(k), str)]
                how = f"the {name} tool"
            else:
                continue
            for target in targets:
                place = _place(target, cwd, home)
                if place is None or inside(place, roots) or inside(place, _SCRATCH):
                    continue
                outside.setdefault(place, how)
    if not outside:
        return []
    # ~/.claude (Claude Code's and this bridge's settings, other jobs' state) and ~/.kimi* (Kimi's)
    # are never a job's to change: listed on their own, first and in full, so they cannot be missed
    base = _place(home, cwd, home) or ""
    own = lambda p: inside(p, [base + "/.claude"]) or p.startswith(base + "/.kimi")
    settings = {p: how for p, how in outside.items() if own(p)}
    elsewhere = {p: how for p, how in outside.items() if p not in settings}
    found = []
    if settings:
        shown = "; ".join(f"{p} (by {how})" for p, how in list(settings.items())[:10])
        found.append(dict(ok=False, text=f"GUARD: touched settings folders no job may change (~/.claude, ~/.kimi*): "
                                         f"{len(settings)} path{'s' if len(settings) != 1 else ''}: {shown}; check "
                                         "and remove what the worker left there"))
    if elsewhere:
        shown = "; ".join(f"{p} (by {how})" for p, how in list(elsewhere.items())[:3])
        found.append(dict(ok=False, text=f"GUARD: wrote or deleted outside the job's folders ({len(elsewhere)} "
                                         f"path{'s' if len(elsewhere) != 1 else ''}), e.g. {shown}; check the brief "
                                         "allowed it (allow a folder with --add-dir)"))
    return found


# ---------------------------------------------------------------- deleting the job's own folders
#
# outside_writes() allows everything inside the working directory, so deleting that directory
# itself (or a folder that holds it) passes it. This check reads any backend's activity log and
# splits each command line into words the way a shell would: a statement counts when its first
# word deletes (rm, rmdir, del, rd, Remove-Item, `git worktree remove`), or when Python removes a
# tree named by a literal path; `powershell -Command`, `bash -c` and `cmd /c` are looked into, and
# a `cd` earlier on the same line is followed. A path built by a script and a pattern like `dir/*`
# (it empties a folder, which a job may well be asked to do) are not followed.

_DELETE_WORDS = {"rm", "rmdir", "del", "erase", "rd", "unlink", "remove-item", "ri", "rimraf"}
_CD_WORDS = {"cd", "chdir", "pushd", "set-location", "sl"}
_PREFIX_WORDS = {"sudo", "command", "nohup", "time", "xargs", "&"}
_SHELL_WORDS = {"powershell", "pwsh", "cmd", "bash", "sh", "zsh"}
_SCRIPT_FLAGS = {"-command", "-c", "/c", "/k", "-lc", "-ic"}
_RMTREE_ARG = re.compile(r"(?:shutil\.rmtree|os\.removedirs|os\.rmdir)\(\s*r?([\"'])(.+?)\1")
# Some activity logs put a multi-line script on one line: a word that starts the next command ends
# the list of things deleted (a PowerShell Verb-Noun, or a common command).
_NEXT_COMMAND = re.compile(r"^(?:[A-Za-z]+-[A-Za-z]+|git|cd|echo|ls|dir|cat|type|python3?|py|node|npm|rg|grep|"
                           r"if|foreach|for|while|do|then|mkdir|cp|mv|copy|move|start|exit)$", re.I)


def _command_text(text):
    """The command line of an activity-log entry: as is, or the `command` of a JSON tool input
    (cut short in the log, the JSON escaping is undone by hand)."""
    t = text.strip()
    if not t.startswith("{"):
        return t
    try:
        data = json.loads(t)
    except ValueError:
        return t.replace('\\"', '"').replace("\\\\", "\\")
    if isinstance(data, dict) and isinstance(data.get("command") or data.get("cmd"), str):
        return data.get("command") or data.get("cmd")
    return t


def _deletions(command, cwd, home, depth=0):
    """(folder the statement ran in, path it deletes, statement) for each deleting statement of a
    command line. Paths are as written; `cwd` follows any `cd` before them on the line."""
    # Python removing a tree named by a literal path, read before the line is cut at `;`
    found = [(cwd, m.group(2), " ".join(m.group(0).split())[:140]) for m in _RMTREE_ARG.finditer(command)]
    for seg in _SEGMENT.split(command):
        try:        # Windows paths keep their separators: a backslash is an escape only before a quote
            words = shlex.split(re.sub(r"\\(?![\"'])", "/", seg), posix=True)
        except ValueError:
            continue
        while words and words[0].lower() in _PREFIX_WORDS:
            words = words[1:]
        if not words:
            continue
        head = words[0].replace("\\", "/").rsplit("/", 1)[-1].lower().removesuffix(".exe")
        statement = " ".join(seg.split())[:140]
        if head in _CD_WORDS and len(words) > 1:
            cwd = _place(words[1], cwd, home) or cwd
        elif head in _SHELL_WORDS and depth < 2:
            flag = next((i for i, w in enumerate(words) if w.lower() in _SCRIPT_FLAGS), None)
            if flag is not None and flag + 1 < len(words):
                script = words[flag + 1] if flag + 2 == len(words) else " ".join(words[flag + 1:])
                found += _deletions(script, cwd, home, depth + 1)
        elif head in _DELETE_WORDS:
            for w in words[1:]:
                if _NEXT_COMMAND.match(w):
                    break
                if not w.startswith("-"):
                    found.append((cwd, w, statement))
        elif head == "git" and "worktree" in words and "remove" in words:
            found += [(cwd, w, statement) for w in words[words.index("remove") + 1:] if not w.startswith("-")]
    return found


def deleted_own_folders(activity_lines, *, cwd, keep=(), home=None):
    """A finding when a job's commands deleted its working directory, one of its --add-dir
    folders, or a folder holding one of them. Works for every backend: it reads the activity log."""
    home = home or os.path.expanduser("~")
    folders = [p for p in (_place(f, cwd, home) for f in [cwd, *keep]) if p]
    hits = {}
    for line in activity_lines:
        m = _GUARD_COMMAND.match(line)
        if not m:
            continue
        for where, target, statement in _deletions(_command_text(m.group(1)), cwd, home):
            place = _place(target, where, home)
            if place and any(f == place or f.startswith(place.rstrip("/") + "/") for f in folders):
                hits.setdefault(place, statement)
    if not hits:
        return []
    place, how = next(iter(hits.items()))
    more = f" and {len(hits) - 1} more" if len(hits) > 1 else ""
    return [dict(ok=False, text=f"GUARD: deleted its own working folder or one that holds it: {place}{more} "
                                f"(`{how}`); the job's work there may be gone, so check before trusting its result")]


def digest(text, started=None, git=_git):
    """Everything the bridge keeps about a final report's result block."""
    data, error = extract(text)
    if data is None:
        return dict(data=None, error=error, findings=[], verdict=None, flags=0)
    findings = verify(data, started, git)
    return dict(data=data, error=None, findings=findings, verdict=data.get("verdict"),
                flags=sum(1 for f in findings if not f["ok"]))


def summary_lines(d):
    """The compact view a supervisor reads before (or instead of) the full report."""
    if not d or d.get("data") is None:
        return ([f"VERDICT: none given ({(d or {}).get('error') or 'no result block'}); read the report below"]
                + [f"  FLAG: {f['text']}" for f in (d or {}).get("findings") or [] if not f["ok"]])
    data, findings = d["data"], d["findings"]
    ok = sum(1 for f in findings if f["ok"])
    lines = [f"VERDICT: {data.get('verdict')}  |  CLAIMS CHECKED: {ok} ok, {d['flags']} FLAGGED"]
    if data.get("summary"):
        lines.append(f"SUMMARY: {data['summary']}")
    lines += [f"  FLAG: {f['text']}" for f in findings if not f["ok"]]
    lines += [f"  SCREENSHOT: {f['text']}" for f in findings if f["ok"] and f.get("capture")]
    for c in _items(data, "commits"):
        if isinstance(c, dict):
            lines.append(f"  COMMIT: {str(c.get('head'))[:10]} on {c.get('branch') or '?'} in {c.get('repo')}")
    checks = [c for c in _items(data, "checks") if isinstance(c, dict)]
    if checks:
        lines.append("  CHECKS: " + "; ".join(f"{c.get('name')}={check_result(c)}"
                                             + (f" ({c['detail']})" if c.get("detail") else "") for c in checks))
    for key, label in (("open", "OPEN"), ("owner", "YOUR TURN"), ("cleanup", "CLEANUP")):
        for item in _items(data, key):
            lines.append(f"  {label}: {item}")
    if d["flags"] == 0 and findings:
        lines.append("  (checks cover existence, sizes, commits and consistency only, not whether the evidence shows what it says)")
    return lines
