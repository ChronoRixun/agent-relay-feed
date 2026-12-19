#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 ChronoRixun
"""Agent Relay Feed: install, list or remove user-scoped relay definitions."""
import argparse
import hashlib
import json
import os
import re
import shlex
import sys
from pathlib import Path

from delegate import PROFILES

AGENTS = Path.home() / ".claude" / "agents"
DELEGATE = Path(__file__).resolve().parent / "delegate.py"
MARKER = re.compile(r"^<!-- generated-by: (?:agent-relay-feed|claude-delegate) sha256:([0-9a-f]{64}) -->\n", re.M)

# Add a profile in delegate.py, then a relay spec here if it needs an Agent tool name.
SPECS = [
    dict(name="gpt-astra-med", profile="gpt-astra-med"),
    dict(name="gpt-astra-high", profile="gpt-astra-high"),
    dict(name="gpt-astra-xhigh", profile="gpt-astra-xhigh"),
    dict(name="gpt-sol-med", profile="gpt-sol-med"),
    dict(name="gpt-sol-high", profile="gpt-sol-med", effort="high", relay_model="sonnet"),
    dict(name="gpt-sol-xhigh", profile="gpt-sol-med", effort="xhigh", relay_model="sonnet"),
    dict(name="gpt-sol62-med", profile="gpt-sol62-med"),
    dict(name="gpt-sol62-high", profile="gpt-sol62-high", relay_model="sonnet"),
    dict(name="gpt-sol62-xhigh", profile="gpt-sol62-xhigh", relay_model="sonnet"),
    dict(name="gpt-astra62-med", profile="gpt-astra62-med"),
    dict(name="gpt-astra62-high", profile="gpt-astra62-high"),
    dict(name="gpt-astra63-med", profile="gpt-astra63-med"),
    dict(name="gpt-astra63-high", profile="gpt-astra63-high"),
    dict(name="gpt-luna-med", profile="gpt-luna-med",
         about="GPT-6-Luna: OpenAI's fast, affordable model for easier tasks; routine chores, scripted edits, "
               "log and file triage, and simple fixes, where Terra or Sol would be overkill."),
    dict(name="gpt-luna-high", profile="gpt-luna-high",
         about="GPT-6-Luna: OpenAI's fast, affordable model for easier tasks, at high effort; routine work that "
               "needs a little more care than gpt-luna-med."),
    dict(name="kimi-k28", profile="kimi-k28"),
    dict(name="kimi-k3", profile="kimi-k3"),
    dict(name="kimi-k31-pro", profile="kimi-k31-pro"),
    dict(name="claude-api-opus", profile="claude-api-opus"),
    dict(name="claude-api-opus-med", profile="claude-api-opus-med"),
    dict(name="claude-api-sonnet", profile="claude-api-sonnet"),
    dict(name="claude-api-haiku", profile="claude-api-haiku"),
    # Nous Portal models: other model families, billed to Nous credits
    dict(name="nous-deepseek-pro", profile="nous-deepseek-pro",
         about="DeepSeek V4 Pro: strong, cheap coding model from another family; can drift on very long tool "
               "chains and write plausible-but-wrong code, so ask for tests. Good for implementation, scripts "
               "and second opinions; not the hardest reverse engineering."),
    dict(name="nous-deepseek-flash", profile="nous-deepseek-flash",
         about="DeepSeek V4.1 Flash: very cheap workhorse for bulk and routine work (gate runs, scripted chores, "
               "log triage, simple fixes)."),
    dict(name="nous-deepseek-flash-1214", profile="nous-deepseek-flash-1214",
         about="DeepSeek V4.1 Flash 1214: the 2026-12-14 update of DeepSeek Flash, cheaper still (input about a "
               "sixth and output about 40% of nous-deepseek-flash's price); bulk and routine work, on trial until it "
               "has proven itself against nous-deepseek-flash."),
    dict(name="nous-mimo-pro", profile="nous-mimo-pro",
         about="Xiaomi MiMo V2.6 Pro: long agentic investigations at very low cost (cached input is almost free); "
               "slow, and prone to repeating searches, so give it clear stop points."),
    dict(name="nous-mimo-flash", profile="nous-mimo-flash",
         about="Xiaomi MiMo V2.6 Flash: the cheap MiMo, about a third of MiMo V2.6 Pro's price with nearly free "
               "cached input; routine chores, log and file triage, and quick reads of large inputs."),
    dict(name="nous-qwen-flash", profile="nous-qwen-flash",
         about="Qwen3.8 Flash: cheap, fast model from Alibaba's Qwen family; routine coding, scripted chores and a "
               "quick second look from another family."),
    dict(name="nous-qwen-max", profile="nous-qwen-max",
         about="Qwen4 Max: Alibaba's flagship Qwen model, about nine times Qwen3.8 Flash's price; harder coding, "
               "longer tasks and second opinions from another family where the Flash models fall short."),
    dict(name="nous-qwen-max-free", profile="nous-qwen-max-free",
         about="Qwen4 Max, free promotion: the same model as nous-qwen-max at no cost while Nous Portal's promotion "
               "lasts. Prefer it to nous-qwen-max while it is free; it stops working, or starts costing, when the "
               "promotion ends."),
    dict(name="nous-glm54", profile="nous-glm54",
         about="Z.ai GLM 5.4: the newest GLM, about half again GLM 5.3's price; long-horizon coding and a "
               "different-family second opinion on implementation work."),
    dict(name="nous-glm53", profile="nous-glm53",
         about="Z.ai GLM 5.3: capable long-horizon coding model, cheaper than GLM 5.4; a different-family second "
               "opinion on implementation work."),
    dict(name="nous-glm53-flash", profile="nous-glm53-flash",
         about="Z.ai GLM 5.3 Flash: the cheap GLM, roughly a seventh of GLM 5.3's price; routine coding, chores "
               "and quick second looks where a full GLM would be overkill."),
    dict(name="nous-gemini-neon-med", profile="nous-gemini-neon-med",
         about="Google Gemini 4 Neon at medium effort: Google's strong all-round model from a lab not otherwise "
               "used; reviews, design questions and second opinions where speed matters."),
    dict(name="nous-gemini-neon-high", profile="nous-gemini-neon-high",
         about="Google Gemini 4 Neon at high effort: reviews of plans, diffs and conclusions, and hard design "
               "questions; one of the dearer Nous models, so not for long builds."),
    dict(name="nous-gemini-neon-xhigh", profile="nous-gemini-neon-xhigh",
         about="Google Gemini 4 Neon at extra-high effort: the deepest Gemini reasoning on Nous, for the hardest "
               "reviews and debugging; the most expensive Gemini option, so keep briefs focused."),
    dict(name="nous-gemini-hydrogen-med", profile="nous-gemini-hydrogen-med",
         about="Google Gemini 4 Hydrogen at medium effort: half Neon's price; routine coding, chores and quick "
               "second looks from Google's family."),
    dict(name="nous-gemini-hydrogen-high", profile="nous-gemini-hydrogen-high",
         about="Google Gemini 4 Hydrogen at high effort: half Neon's price; implementation work and second "
               "opinions that need more care than the medium variant."),
    # Free models from xKiro, run by the Kimi CLI: no money, a per-job token cap
    dict(name="xkiro-qwen-max", profile="xkiro-qwen-max",
         about="Qwen3.7 Max, free on xKiro: an earlier Qwen flagship, at no cost; routine and medium coding, chores "
               "and second opinions without spending credits."),
    dict(name="xkiro-muse-ember", profile="xkiro-muse-ember",
         about="Meta Muse Ember 1.1, free on xKiro: a model family not otherwise used here, on trial; second "
               "opinions and small tasks until it has proven itself."),
    # Google Antigravity models, run by the Antigravity CLI on the owner's Google account and plan quota
    dict(name="agy-hydrogen", profile="agy-hydrogen",
         about="Google Gemini 4 Hydrogen through Antigravity: the model of Antigravity's free plan (a weekly "
               "quota, no money); routine coding, chores, file and log triage, and a second look from Google's "
               "family."),
    dict(name="agy-neon-high", profile="agy-neon-high",
         about="Google Gemini 4 Neon at high effort through Antigravity: needs a Google AI Pro or Ultra plan; "
               "harder coding, longer tasks and second opinions."),
    dict(name="agy-neon-xhigh", profile="agy-neon-xhigh",
         about="Google Gemini 4 Neon at extra-high effort through Antigravity: needs a Google AI Pro or Ultra "
               "plan; the deepest Neon reasoning, for hard design and debugging."),
    dict(name="agy-carbon", profile="agy-carbon",
         about="Google Gemini 4 Carbon through Antigravity: needs a Google AI Pro or Ultra plan; Google's "
               "strongest model, for the hardest problems and reviews of plans, diffs and conclusions."),
    dict(name="agy-orchestrator", profile="agy-orchestrator",
         about="Antigravity's Orchestrator (Gemini 4 Neon) through Antigravity: needs a Google AI Pro or Ultra "
               "plan; plans and splits large tasks across its own subagents."),
]

SANDBOX_NOTE = {
    "claude-api": ("`read` uses Claude Code plan mode; `write` uses acceptEdits for the working directory "
                   "and authorized --add-dir folders, and it can run no shell commands except the bridge's own "
                   "(phase, ask, lease and the like) and any the owner allowed in the config. So if the caller's "
                   "task needs builds, tests, git, scripts or other commands and the caller did not ask for `full`, "
                   "do not start the job: reply that it needs `--mode full` with the owner's say-so, and stop. "
                   "Never choose `full` yourself. "
                   "These are tool permission rules, not an OS sandbox. `full` bypasses permissions. "
                   "Use ONLY when the owner has approved this specific run; pass --approved with the approval note. "
                   "Copy any owner-specified --max-usd cap. Every follow-up needs its own approval. "
                   "Never invent an approval or read, create or copy API keys; the runner loads the configured key file."),
    "codex": ("`read` uses Codex's read-only sandbox, and `write` allows writes inside `--cwd`, "
              "`--add-dir` folders and the progress folder (network allowed). `full` turns the sandbox off. "
              "MCP servers are off; add `--mcp <server>` only when the caller's request names that MCP server "
              "(for example REA), and only the servers the caller names."),
    "agy": ("`read` and `write` run Antigravity's auto mode in its Windows sandbox: edits and safe, reversible "
            "commands are approved, and `read` also denies writes to `--cwd` and `--add-dir` folders. `write` "
            "may take `--agy-mode accept-edits` (edits, but no commands) when the caller asks for it. Headless "
            "runs cannot ask for approval, so a refused tool call ends the turn and the job reports what was "
            "refused. `full` approves every tool call and turns the sandbox off. Uses the owner's Antigravity "
            "plan quota, not money; models other than Gemini 4 Hydrogen need a Google AI Pro or Ultra plan."),
    "kimi": ("Kimi has no sandbox in this mode: commands and edits run without approval prompts. "
             "`read` and `write` are instructions, not enforced limits. Copy the caller's limits exactly."),
}

BODY = """---
name: {name}
description: {description_yaml}
model: {relay_model}
tools: Bash, Read, Write
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright 2026 ChronoRixun -->

You are a relay to an external coding agent: **{model_line}**. You do not do the task yourself, and you do not plan, research, check or edit anything on your own. You pass the caller's brief to that model, wait for it to finish, and return its answer unchanged.

## 1. Write the brief

{brief_setup}

Use the Write tool to save the caller's request as a Markdown file at `{inbox}/<short-slug>-<4 random letters>.md`.

- Copy the caller's instructions **verbatim**: goal, paths, constraints, things not to touch, and the report they want. Do not summarize, shorten, reinterpret or add your own plan.
- If the caller gave context such as file contents, findings or error messages, include it too.
- If the caller names a project brief or other file to put in front of the task, do not copy it into your brief file; pass it with `--preamble` instead.

## 2. Start the job

Run this with the Bash tool and **always set the Bash timeout to 600000**:

```
{command} run {profile}{effort_flag} --name "<3-6 word title of the task>" --prompt-file "<brief path>" --cwd "<working directory>" --mode <mode>
```

- `--name`: a short title for the task in your own words (it is what the owner sees on the status board and in alerts).
- `--cwd`: the project directory the caller named. If none was named, use your own current working directory.
- `--mode`: `read` if the caller asked for analysis, review or investigation only, or said not to change files. `write` for normal work (the default). `full` only if the caller explicitly asks for unrestricted access. {sandbox_note}
- `--preamble "<file>"`: once for each project brief or role file the caller wants placed before the task.
- `--add-dir "<dir>"`: once for each extra directory that may be written outside the working directory: every folder the caller says may be written, and every folder the caller wants a report or other output saved in.
- `--effort <effort>`: {effort_note} Only change effort if the caller explicitly asks.
- **Follow-ups:** if the caller sends you more instructions after an earlier job, write the new message to a new brief file and add `--resume <job id>` using the JOB id from your previous run. This continues the same conversation with the model.

## 3. Wait until it finishes

The output starts with `STARTED: <job id>` and then a `STATUS:` line.

- If `STATUS: running`, run `{command} wait <job id> --wait 580` in the **foreground** with the Bash timeout set to 600000, and repeat that same call for as long as it says `STATUS: running`. Do not use `run_in_background`, and do not end your turn or reply while the job runs: every reply you give before the end reaches the caller as a message and costs them a turn. Reply exactly once, when the job has finished.
- Never start a second copy of the same job. If a Bash call times out or its output is cut off, run `{command} list` to find the job id, then `wait` on it.
- Only run `{command} cancel <job id>` if the caller asks you to stop.

## 4. Return the result

Reply with:

1. One line: `{name} | job <job id> | <status> | <duration> | session <session id or none>`
2. Every line printed before `----- RESULT -----` that starts with `VERDICT:`, `SUMMARY:`, `FLAG:`, `SCREENSHOT:`, `COMMIT:`, `CHECKS:`, `OPEN:`, `YOUR TURN:`, `CLEANUP:`, `APPROVAL RECORDED:`, `API COST`, `NOUS COST`, `TEMP LEFT:` or `FIX:`, **verbatim** and in order. These are the bridge's own checks of the result; never drop a `FLAG` line.
3. The text between `----- RESULT -----` and `----- END RESULT -----`, **verbatim**. Do not paraphrase, trim, reformat or add commentary, and do not check the model's claims; the caller will judge them.
4. If the status is not `done`, include the ERRORS and STDERR lines exactly as printed.
5. The `REPORT FILE`, `PROGRESS NOTES` and `ACTIVITY LOG` paths exactly as printed, so the caller can find them later.
"""

CODEX_SKILL = "message-claude"
OVERRIDES = "agent-overrides.json"
FRONT = re.compile(r"^(description|model):[ \t]*(.*)$", re.M)


def overrides_path(home):
    return Path(home) / ".claude" / "delegate" / OVERRIDES


def load_overrides(home):
    """The owner's own description / relay model per relay name; they survive reinstalls."""
    try:
        data = json.loads(overrides_path(home).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if isinstance(v, dict)} if isinstance(data, dict) else {}


def front_matter(text):
    """The description and model lines of an installed definition's YAML header."""
    if not text.startswith("---\n") or "\n---\n" not in text[4:]:
        return {}
    head = text[4:text.index("\n---\n", 4)]
    out = {}
    for key, value in FRONT.findall(head):
        value = value.strip()
        if value.startswith('"'):
            try:
                value = json.loads(value)
            except ValueError:
                continue
        if isinstance(value, str) and value:
            out[key] = value
    if "model" in out and not re.fullmatch(r"[\w.\[\]-]+", out["model"]):
        del out["model"]
    return out


def generate(spec, home=None, delegate=None, python=None, *, plugin=False):
    """Render one definition, including a checksum of all generated content."""
    home = Path.home() if home is None else Path(home)
    own = {} if plugin else load_overrides(home).get(spec["name"], {})
    delegate = DELEGATE if delegate is None else Path(delegate)
    python = Path(sys.executable) if python is None else Path(python)
    prof = PROFILES[spec["profile"]]
    effort = spec.get("effort", prof["effort"])
    model_line = (f"{prof['label']} from Nous Portal, running in the Kimi CLI" if prof.get("provider") == "nous"
                  else f"{prof['label']}, running in the Kimi CLI" if prof.get("provider") == "xkiro"
                  else f"{prof['model']} at {effort} effort, running in the Antigravity CLI (agy)" if prof["backend"] == "agy"
                  else f"{prof['model']} at {effort} effort, running in the {prof['backend']} CLI")
    description = (f"External worker: {model_line}. Give it a self-contained brief with goal, "
                   "working directory, paths, evidence, constraints, permitted edits and the report you want. "
                   "Say 'read-only' for analysis. Send follow-ups to the same agent to continue its session.")
    if spec.get("about"):
        description = spec["about"] + " " + description
    if prof["backend"] == "kimi":
        description += " Kimi runs unsandboxed without approval prompts."
    if prof["backend"] == "agy":
        description += (" Uses the owner's Google Antigravity plan quota"
                        + (" (the free plan has this model)." if prof.get("plan") == "free"
                           else "; needs a Google AI Pro or Ultra plan."))
    if prof.get("provider") == "nous":
        description += (" Billed to Nous Portal credits (small monthly budget) with a per-job spend cap; "
                        "pass --max-usd only if the caller sets one.")
    if prof.get("provider") == "xkiro":
        description += (" A free model on the owner's xKiro account: no money, it uses the daily free-model quota and "
                        "then bonus tokens, with a per-job token cap; pass --max-tokens only if the caller sets one.")
    if prof["backend"] == "claude-api":
        description += " Use ONLY when the owner has approved this specific run; pass --approved with the approval note. Billed to Anthropic API credits."
    if isinstance(own.get("description"), str) and own["description"].strip():
        description = " ".join(own["description"].split())
    relay_model = own.get("model") if isinstance(own.get("model"), str) else None
    command = ('python "${CLAUDE_PLUGIN_ROOT}/delegate.py"' if plugin else
               f"{shlex.quote(python.as_posix())} {shlex.quote(delegate.resolve().as_posix())}")
    brief_setup = ("First use Bash to resolve and create the inbox:\n\n```sh\n"
                   "python -c \"from pathlib import Path; p = Path.home() / '.claude' / 'delegate' / 'inbox'; "
                   "p.mkdir(parents=True, exist_ok=True); print(p.as_posix())\"\n```\n\n"
                   "Use the printed absolute path below as `<resolved inbox>`. If Python 3 is `python3` "
                   "on this machine, use `python3` in every command. The plugin root in these commands "
                   "is substituted inline by Claude Code; do not read it from the Bash environment."
                   if plugin else "")
    text = BODY.format(
        name=spec["name"], profile=spec["profile"], model_line=model_line,
        description_yaml=json.dumps(description),
        relay_model=relay_model or spec.get("relay_model", "haiku"),
        inbox="<resolved inbox>" if plugin else (home / ".claude" / "delegate" / "inbox").as_posix(),
        command=command, brief_setup=brief_setup,
        effort_flag=((f" --effort {effort}" if "effort" in spec else "") +
                     (' --approved "<owner approval: who/when/why>"' if prof["backend"] == "claude-api" else "")),
        effort_note=f"Always pass `--effort {effort}` for this variant." if "effort" in spec
                    else "Use the profile default unless the caller requests an override.",
        sandbox_note=SANDBOX_NOTE[prof["backend"]])
    return stamp(text)


def stamp(text):
    """The text with a checksum line, so that later installs can tell it from one the user changed."""
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    # Keep YAML frontmatter first; the checksum covers the whole definition except its marker.
    end = text.index("\n---\n", 4) + len("\n---\n")
    return text[:end] + f"<!-- generated-by: agent-relay-feed sha256:{digest} -->\n" + text[end:]


def is_generated(text):
    matches = list(MARKER.finditer(text))
    if len(matches) != 1:
        return False
    match = matches[0]
    body = text[:match.start()] + text[match.end():]
    return hashlib.sha256(body.encode("utf-8")).hexdigest() == match.group(1)


def codex_skill(home=None, delegate=None, *, uninstall=False, force=False):
    """Install (or remove) the skill that lets Codex message Claude sessions, with this bridge's path filled in.
    Returns False when a file that is not ours stays as it is."""
    root = Path(home) / ".codex" if home else Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    path = root / "skills" / CODEX_SKILL / "SKILL.md"
    if path.is_symlink() or path.parent.is_symlink():
        print(f"refused symlink: {path}")
        return False
    exists = path.exists()
    old = path.read_text(encoding="utf-8") if exists else ""
    if exists and not is_generated(old) and not force:
        print(f"kept user-modified/unmanaged file: {path} (use --force to override)")
        return False
    if uninstall:
        if exists:
            path.unlink()
            if not any(path.parent.iterdir()):
                path.parent.rmdir()
            print("removed", path)
        return True
    delegate = DELEGATE if delegate is None else Path(delegate)
    command = " ".join(f'"{p}"' if " " in p else p for p in (Path(sys.executable).as_posix(), delegate.resolve().as_posix()))
    if command.startswith('"'):
        command = "& " + command        # PowerShell runs a quoted program only after &
    template = Path(__file__).resolve().parent / "codex" / "skills" / CODEX_SKILL / "SKILL.md"
    text = stamp(template.read_text(encoding="utf-8").replace("{command}", command))
    if old == text:
        print("unchanged", path)
        return True
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    print("wrote", path)
    return True


def main(argv=None, *, home=None, delegate=None):
    user_home = home
    home = Path.home() if home is None else Path(home)
    agents = home / ".claude" / "agents"
    ap = argparse.ArgumentParser(description=__doc__)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--list", action="store_true", help="list available relays and installed state")
    mode.add_argument("--uninstall", action="store_true", help="remove generated relay files; keep job data")
    ap.add_argument("--only", nargs="+", metavar="NAME", help="select names (space or comma separated)")
    ap.add_argument("--force", action="store_true", help="replace/remove even user-modified relay files")
    ap.add_argument("--keep-description", action="store_true",
                    help="before replacing a file, save its own description and relay model to "
                         f"~/.claude/delegate/{OVERRIDES}, so this and later installs keep them")
    ap.add_argument("--codex-skill", action="store_true",
                    help=f"only install (or with --uninstall remove) the {CODEX_SKILL} skill for Codex")
    args = ap.parse_args(argv)
    if args.codex_skill:
        if args.only or args.list or args.keep_description:
            ap.error("--codex-skill goes only with --uninstall and --force")
        return 0 if codex_skill(user_home, delegate, uninstall=args.uninstall, force=args.force) else 1
    names = {n for group in (args.only or []) for n in group.split(",")}
    unknown = names - {s["name"] for s in SPECS}
    if unknown:
        ap.error("unknown relay(s): " + ", ".join(sorted(unknown)))
    failed = False
    for spec in SPECS:
        if names and spec["name"] not in names:
            continue
        path = agents / f"{spec['name']}.md"
        # Symlinks must never redirect writes/removals into another location.
        if path.is_symlink():
            print(f"refused symlink: {path}")
            failed = True
            continue
        exists = path.exists()
        old = path.read_text(encoding="utf-8") if exists else ""
        state = "generated" if exists and is_generated(old) else "modified/unmanaged" if exists else "not installed"
        if args.list:
            effort = spec.get("effort", PROFILES[spec["profile"]]["effort"])
            print(f"{spec['name']:16} profile={spec['profile']} effort={effort} [{state}]")
            continue
        if exists and not is_generated(old) and not args.force:
            print(f"kept user-modified/unmanaged file: {path} (use --force to override)")
            failed = True
            continue
        if args.uninstall:
            if exists:
                path.unlink()
                if path.exists():
                    raise OSError(f"removal verification failed: {path}")
                print("removed", path)
            continue
        if exists and args.keep_description:
            theirs = front_matter(old)
            ours = front_matter(generate(spec, home=home, delegate=delegate))
            kept = {k: v for k, v in theirs.items() if v != ours.get(k)}
            if kept:
                saved = load_overrides(home)
                saved[spec["name"]] = {**saved.get(spec["name"], {}), **kept}
                target = overrides_path(home)
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(json.dumps(saved, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
                print(f"kept {' and '.join(sorted(kept))} of {spec['name']} in {target}")
        text = generate(spec, home=home, delegate=delegate)
        if old == text:
            print("unchanged", path)
            continue
        agents.mkdir(parents=True, exist_ok=True)
        (home / ".claude" / "delegate" / "inbox").mkdir(parents=True, exist_ok=True)
        with path.open("w" if exists else "x", encoding="utf-8", newline="\n") as f:
            f.write(text)
        if path.read_text(encoding="utf-8") != text:
            raise OSError(f"write verification failed: {path}")
        print("wrote", path)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
