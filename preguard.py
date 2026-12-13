# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 ChronoRixun
"""Stop an unsandboxed worker's tool call before it runs when it would write or delete outside its job.

Kimi and Nous workers have no sandbox: what they write is only read back from their tool calls after the job,
and a write the brief forbade has already happened by then. The Kimi CLI can ask a program before each tool call
(a PreToolUse hook): Nous jobs, which run in a Kimi home of their own, get this script as that hook. It reads the
call from stdin, runs the same checks the bridge runs after the job (results.outside_writes and
results.deleted_own_folders), and refuses the call (exit code 2, the reason on stderr) when they would flag it:

- a write, move or delete outside the working directory, the --add-dir folders and the job's own folders;
- anything written under ~/.claude or ~/.kimi* other than the job's own notes;
- deleting the working directory, an --add-dir folder, or a folder holding one of them;
- in read mode, a file tool writing inside the working directory too.

The rules come from guard.json, which the runner writes into the job folder before the worker starts. The checks
read absolute paths in shell commands and the paths file tools name; a path a script builds at run time is not
seen, so the check after the job stays. Anything unexpected here allows the call: the guard must never be the
reason a job cannot work.
"""
import json
import re
import sys
from pathlib import Path

POLICY = "guard.json"
BLOCKED_LOG = "guard-blocked.jsonl"


def decide(policy, tool_name, tool_input):
    """The reason to refuse this tool call, or None to let it run."""
    import results
    cwd = policy.get("cwd") or "."
    allowed = list(policy.get("allowed") or [])
    home = policy.get("home") or None
    read_only = policy.get("mode") == "read"
    args = tool_input if isinstance(tool_input, dict) else {}
    event = json.dumps(dict(tool_calls=[dict(function=dict(name=str(tool_name or ""), arguments=json.dumps(args)))]))
    found = results.outside_writes([event], cwd=cwd, allowed=allowed, home=home, cwd_writable=not read_only)
    command = args.get("command") or args.get("cmd")
    if isinstance(command, str):
        found += results.deleted_own_folders([f"00:00:00  command (exit 0): {command}"], cwd=cwd,
                                             keep=policy.get("keep") or [], home=home)
    if not found:
        return None
    text = found[0]["text"]
    paths = re.findall(r"(?:e\.g\. |: )([A-Za-z]:/[^ ;()`]*|/[^ ;()`]*)", text)
    where = paths[0] if paths else "a path outside the job"
    if "settings folders" in text:
        why = f"it would change {where}, under ~/.claude or ~/.kimi*, which no job may change"
    elif "own working folder" in text:
        why = f"it would delete {where}, the job's own working folder or one that holds it"
    else:
        why = f"it would write or delete {where}, outside the job's working folder and the folders it was given"
    return (f"BLOCKED by the relay bridge before it ran: {why}. This job may not change that. Do not try another "
            f"way around it: if the task really needs it, stop and say so in your report (or ask your supervisor "
            f"with the bridge's ask command).")


def main(argv=None, stdin=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        jd = Path(argv[0])
        policy = json.loads((jd / POLICY).read_text(encoding="utf-8"))
        data = json.loads((stdin or sys.stdin).read() or "{}")
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        reason = decide(policy, data.get("tool_name"), data.get("tool_input"))
    except Exception:
        return 0                    # never stop a job because the guard itself went wrong
    if not reason:
        return 0
    try:
        with open(jd / BLOCKED_LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(dict(tool=data.get("tool_name"), id=data.get("tool_call_id"), reason=reason)) + "\n")
    except OSError:
        pass
    sys.stderr.write(reason + "\n")
    return 2


if __name__ == "__main__":
    sys.exit(main())
