---
name: delegate
description: Use when the user asks to hand coding, review or investigation work to an external worker (Codex, Kimi, Nous Portal, Google Antigravity's own agy CLI, or owner-approved Claude API), to check on or answer a delegated background job, or to follow up on one.
---
<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright 2026 ChronoRixun -->

# Delegating work with Agent Relay Feed

Agent Relay Feed runs other coding agents in the background on this machine and
keeps track of them. The user must authorize the task and its scope; do not
delegate merely to use an available model.

## Where the bridge is

This file is `<root>/antigravity/skills/delegate/SKILL.md`. `<root>` (three
folders up from this file) is the plugin's root and holds `delegate.py`. Use
its absolute path in every command, quoted: `python "<root>/delegate.py" ...`.
Use `python3` if that is the machine's Python 3 command.

Run the bridge's commands **outside Antigravity's terminal sandbox**. They keep
job data in `~/.claude/delegate/`, which the sandbox hides, and they start
detached workers that need the network and the user's own CLI sign-ins. If the
user is asked to approve such a command, say what it does in one line.

## Choosing a worker

```sh
python "<root>/delegate.py" profiles
```

lists the profiles. They are configured names, not proof that a model is
available or that its CLI is installed and signed in. The families:

- `gpt-*`: OpenAI models through the Codex CLI (its own sandbox).
- `kimi-*`: Kimi through the Kimi CLI. No sandbox: `read`/`write` are
  instructions only.
- `nous-*`: other model families from Nous Portal, through the Kimi CLI (no
  sandbox), billed to the owner's Nous credits with a spend cap per job.
- `agy-*`: Gemini models through the Antigravity CLI on the owner's Google
  plan. `agy-hydrogen` is the free plan's model; the others need Google AI Pro
  or Ultra.
- `claude-api-*`: Claude on prepaid API credits. Use ONLY when the owner
  approved this specific run, and pass `--approved "<who / when / why>"` with
  that approval (each follow-up needs its own). Never invent an approval and
  never read, create or copy an API key.

## Starting a job

1. Write a self-contained brief to a new file in `~/.claude/delegate/inbox/`
   (create the folder if needed): goal, working directory, relevant paths and
   findings, what may change, files not to touch, checks to run, and the report
   wanted. Keep the user's constraints word for word. The worker sees only the
   brief, not this conversation.
2. Start it and return at once:

```sh
python "<root>/delegate.py" run <profile> --name "<3-6 word title>" --prompt-file "<brief path>" --cwd "<working directory>" --mode <read|write|full> --wait 0
```

- `--mode read` for review or investigation, `write` for authorized edits
  (the default), `full` only when the user explicitly asks for unrestricted
  access. For `agy-*` profiles, `read` and `write` run agy's auto mode in its
  sandbox; add `--agy-mode accept-edits` to a `write` job only when the user
  wants edits without commands.
- `--add-dir DIR` adds a folder the worker may write. `--effort VALUE`
  overrides the profile's effort.
- Do not authorize commits, pushes, publishing, messages, games or desktop
  control unless the user asked for them.

The command prints `STARTED: <job id>`. A job keeps running after any wait
returns; never start a duplicate to check on it.

## Waiting, questions and follow-ups

```sh
python "<root>/delegate.py" wait <job id> --wait 240
```

returns when the job finishes, asks a question, or the wait ends; run it again
to keep waiting. With several jobs, `python "<root>/delegate.py" wait --any`
wakes once per outcome or question, and `board` prints one line per running job
(stage, time, question, slots). Do not poll in a tight loop.

- A worker's question shows as `ASKING`. Relay it to the user unless the brief
  already answers it, then `python "<root>/delegate.py" answer <job id> "<answer>"`.
- `tell <job id> "<text>"` sends a running job a message; `cancel <job id>`
  stops it (only when the user asks).
- To follow up on a finished job, write a new brief and run
  `run <same profile> --resume <job id> --prompt-file "<brief>" --wait 0`; it
  continues the same worker session.
- `report <job id>` prints the final report again.

## Reporting back

Return the worker's report with its job id, status and duration. Reports are the
worker's claims: the result block's automatic checks mark claims that did not
hold with `FLAG` lines, but they are a first pass, not proof. Review changes
before presenting them as verified.

Details: `<root>/README.md`, and in `<root>/docs/`: `CLI.md` (every command),
`SUPERVISING.md` (many agents at once), `BACKENDS.md` (profiles, access modes),
`ANTIGRAVITY.md` (this plugin), `SLOTS.md`, `FEED.md`, `CONFIG.md`.
