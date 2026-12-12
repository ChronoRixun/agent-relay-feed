---
name: delegate
description: Use when asked to delegate coding, review, or investigation to an external Codex, Kimi, Google Antigravity or owner-approved Claude API agent, or monitor and follow up on a delegated background task.
---
<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright 2026 ChronoRixun -->

Use Agent Relay Feed when the user wants external coding work, an independent
review, or a background investigation. The user must authorize the task and its
scope. Do not delegate merely to consume an available model.

Select one of the plugin agents using its full namespaced name:

| Agent | Backend | Effort |
|---|---|---|
| `agent-relay-feed:gpt-astra-med` | Codex | medium |
| `agent-relay-feed:gpt-astra-high` | Codex | high |
| `agent-relay-feed:gpt-astra-xhigh` | Codex | xhigh |
| `agent-relay-feed:gpt-sol-med` | Codex | medium |
| `agent-relay-feed:gpt-sol-high` | Codex | high |
| `agent-relay-feed:gpt-sol-xhigh` | Codex | xhigh |
| `agent-relay-feed:gpt-sol62-med` | Codex | medium |
| `agent-relay-feed:gpt-sol62-high` | Codex | high |
| `agent-relay-feed:gpt-sol62-xhigh` | Codex | xhigh |
| `agent-relay-feed:gpt-astra62-med` | Codex | medium |
| `agent-relay-feed:gpt-astra62-high` | Codex | high |
| `agent-relay-feed:gpt-astra63-med` | Codex | medium |
| `agent-relay-feed:gpt-astra63-high` | Codex | high |
| `agent-relay-feed:gpt-luna-med` | Codex | medium |
| `agent-relay-feed:gpt-luna-high` | Codex | high |
| `agent-relay-feed:kimi-k28` | Kimi | max |
| `agent-relay-feed:kimi-k3` | Kimi | high |
| `agent-relay-feed:kimi-k31-pro` | Kimi | max |
| `agent-relay-feed:claude-api-opus` | Claude API credits | high |
| `agent-relay-feed:claude-api-opus-med` | Claude API credits | medium |
| `agent-relay-feed:claude-api-sonnet` | Claude API credits | high |
| `agent-relay-feed:claude-api-haiku` | Claude API credits | medium |
| `agent-relay-feed:nous-deepseek-pro` | Nous Portal credits (Kimi CLI) | high |
| `agent-relay-feed:nous-deepseek-flash` | Nous Portal credits (Kimi CLI) | high |
| `agent-relay-feed:nous-mimo-pro` | Nous Portal credits (Kimi CLI) | default |
| `agent-relay-feed:nous-mimo-flash` | Nous Portal credits (Kimi CLI) | default |
| `agent-relay-feed:nous-qwen-flash` | Nous Portal credits (Kimi CLI) | default |
| `agent-relay-feed:nous-qwen-max` | Nous Portal credits (Kimi CLI) | high |
| `agent-relay-feed:nous-qwen-max-free` | Nous Portal free promotion (Kimi CLI) | high |
| `agent-relay-feed:nous-glm54` | Nous Portal credits (Kimi CLI) | high |
| `agent-relay-feed:nous-glm53` | Nous Portal credits (Kimi CLI) | high |
| `agent-relay-feed:nous-glm53-flash` | Nous Portal credits (Kimi CLI) | high |
| `agent-relay-feed:nous-gemini-neon-med` | Nous Portal credits (Kimi CLI) | medium |
| `agent-relay-feed:nous-gemini-neon-high` | Nous Portal credits (Kimi CLI) | high |
| `agent-relay-feed:nous-gemini-neon-xhigh` | Nous Portal credits (Kimi CLI) | xhigh |
| `agent-relay-feed:nous-gemini-hydrogen-med` | Nous Portal credits (Kimi CLI) | medium |
| `agent-relay-feed:nous-gemini-hydrogen-high` | Nous Portal credits (Kimi CLI) | high |
| `agent-relay-feed:agy-hydrogen` | Antigravity, free plan | high |
| `agent-relay-feed:agy-neon-high` | Antigravity, Pro or Ultra plan | high |
| `agent-relay-feed:agy-neon-xhigh` | Antigravity, Pro or Ultra plan | xhigh |
| `agent-relay-feed:agy-carbon` | Antigravity, Pro or Ultra plan | high |
| `agent-relay-feed:agy-orchestrator` | Antigravity, Pro or Ultra plan | high |

Nous Portal relays bill the owner's Nous credits and need the owner's key file;
they run through the Kimi CLI, so they are unsandboxed like Kimi. Each job has a
spend cap and the month has a budget; `delegate.py board` shows the month's spend.

Antigravity relays run the owner's `agy` CLI on their Google plan's quota (the
free plan has only Gemini 4 Hydrogen). `read` and `write` run agy's auto mode in
its sandbox; a tool call it refuses ends the job with a `FIX:` line. Pass
`--agy-mode accept-edits` with `--mode write` only when the caller asks for edits
without commands.

Use Claude API relays ONLY when the owner approved this specific run. Include
the approval note so the relay passes `--approved "<who/when/why>"`, and copy any
`--max-usd` limit. Each follow-up needs fresh approval. Never invent an approval
or read/create an API key. `delegate.py spend` shows recorded API costs; caps are
checked when cost is reported and can overshoot during an API request. Claude
read/write modes use plan/acceptEdits permissions, not an OS sandbox.

These labels are configured profiles, not promises of model availability. Check
installed/authenticated CLIs and profile IDs before the first delegation:

```sh
python "${CLAUDE_PLUGIN_ROOT}/delegate.py" profiles
```

Use `python3` when necessary. Read `${CLAUDE_PLUGIN_ROOT}/README.md` for an overview and
`${CLAUDE_PLUGIN_ROOT}/docs/` for details: `CLI.md` (every command), `SUPERVISING.md`
(running many agents), `BACKENDS.md` (profiles and access modes), `SLOTS.md`, `FEED.md`,
`CONFIG.md` and `INSTALL.md` (setup and uninstall).
Plugin-root references are substituted inline, not Bash environment variables.

Give the Agent tool a self-contained brief: goal, working directory, relevant
paths and findings, allowed changes, files not to touch, desired checks, and the
final report. Preserve the user's constraints verbatim. Use read mode for a
review or investigation, write for authorized edits, and full only if explicitly
authorized. Kimi is unsandboxed in every mode; read/write are instructions only.
Never imply filesystem protection for Kimi. Do not authorize commits, pushes,
publishing, messages, games, or desktop interaction unless the user requested them.
When splitting authorized work, assign distinct file ownership and tell workers
they share the codebase and must accommodate others' edits.

A running job keeps going after a wait call returns. Keep waiting on its job ID;
never start a duplicate. Send follow-ups to the same relay so it can resume the
external session. Cancel only when requested. Return the relay report and its
paths without claiming its results have been independently verified. Review
claims and changes before presenting them as verified work.

When several jobs run, supervise them with the bridge instead of reading logs
(`docs/SUPERVISING.md` describes the workflow and `docs/CLI.md` each command):

- `delegate.py board` prints one line per running job and Claude Code subagent:
  stage, time, open question and slots held. `delegate.py digest` sums up what
  finished and what still needs a look.
- `delegate.py wait --any` in one background call wakes you once per outcome,
  question or subagent cut off by a connection error. Do not poll.
- `delegate.py tell <job> "<text>"` sends a running job a message;
  `delegate.py answer <job> "<text>"` answers its open question.
- `delegate.py run ... --after <job>` queues a job behind another.
- `delegate.py bg -- <command>` runs a long command as its own job.
- Finished jobs end with a result block whose claims are checked automatically;
  FLAG lines mark claims that did not hold. Checks are a first pass, not proof.

Use `/agent-relay-feed:feed` when the user asks to see background task activity.
The feed reads local logs that may include sensitive prompts and project data.
