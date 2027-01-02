# Backends and profiles

[Back to the README](../README.md)

A *profile* names a backend, a model, an effort and a label. `python delegate.py profiles` lists them and shows whether
each backend's CLI was found. You only need the backends you use.

- [Codex](#codex) · [Kimi](#kimi) · [Nous Portal](#models-from-nous-portal) · [xKiro](#free-models-from-xkiro) ·
  [Claude API credits](#claude-via-prepaid-api-credits) · [Google Antigravity](#google-antigravity) ·
  [Access modes](#access-modes) ·
  [The relay agents](#the-relay-agents) · [Adding a profile](#adding-a-profile)

## Codex

Install the [Codex CLI](https://developers.openai.com/codex/cli) and sign in. The bridge looks at every copy it can
find (the Codex desktop app's own, including the Microsoft Store app's, older copies left in
`%LOCALAPPDATA%/OpenAI/Codex/bin`, and `codex` on PATH) and runs the one with the newest `codex --version`: new models
need a current CLI, and an older copy can refuse a model the app offers. Set `DELEGATE_CODEX` to the executable path to
choose one yourself. Sandbox support
depends on your platform and CLI version; see [Codex security](https://developers.openai.com/codex/security).

Codex relay jobs do not inherit your Codex tools: every MCP server and plugin in your Codex config
(`$CODEX_HOME/config.toml`, default `~/.codex/config.toml`) is switched off for the job with
`-c <kind>.<name>.enabled=false`, and ChatGPT app connectors with `-c features.apps=false`, unless the name is listed
in `codex_mcp_allow` / `codex_plugins_allow`. This keeps a background agent away from desktop control, messaging and
account tools you use interactively. Names containing a dot cannot be addressed by `codex -c` and stay as configured.
Codex subagents are off for relay jobs too (`-c agents.enabled=false`): a helper a worker started would be out of the
bridge's sight and slots, and Codex would otherwise describe every agent in `~/.codex/agents` to each job.
Kimi jobs are unaffected.

A server only some jobs need (one that starts a virtual machine, say) can be offered instead of allowed: list it in
`codex_mcp_on_request`, and a job that needs it asks with `run ... --mcp <name>`. Every other job keeps it switched
off. A name not on that list is refused before the job is made. The Codex relays pass `--mcp` only when the caller's
request names the server.

`codex_exec_yield_ms` sets how long a Codex script may run before it hands back to the model unasked (Codex's own
default is 30000 ms). A larger value saves model requests while a worker waits on `ask`, `lease` or a long command.

A sandboxed Codex worker cannot write the lease file, so its runner takes and returns slots for it
([SLOTS](SLOTS.md)). On Windows, sandboxed Codex jobs remove WindowsApps entries from their child PATH to avoid Store
shell alias failures.

The Codex Windows sandbox runs commands under a restricted token, and some tools cannot start under it. MSYS2 and
Cygwin shells are one: their bash fails while creating its signal pipe (Win32 error 5), so builds that need MSYS2 fail
in `read` and `write` mode. This is a limit of the sandbox, not something the bridge can lift. Give such work to a
Codex job in `full` mode (only when the owner allows unsandboxed work), or to a Kimi or Claude API worker.

## Kimi

Install the Kimi CLI and sign in, following your distribution's instructions. Kimi is discovered from `kimi` on PATH;
on Windows the bridge prefers the npm package's `main.mjs` through Node to preserve multiline prompts, and
`DELEGATE_KIMI_MAIN` overrides that module path. CLI authentication and other settings remain those of your installed
tools.

## Models from Nous Portal

[Nous Portal](https://portal.nousresearch.com/models) sells access to many model families through one
OpenAI-compatible API, billed to Nous credits. Thirteen of them are profiles here, each run by the Kimi CLI:

| Profile | Model | Suited to |
|---|---|---|
| `nous-deepseek-flash` | DeepSeek V4.1 Flash | cheap bulk and routine work |
| `nous-deepseek-flash-1214` | DeepSeek V4.1 Flash 1214 (Dec 14 update) | the same work, cheaper still; on trial |
| `nous-mimo-pro` | Xiaomi MiMo V2.6 Pro | long investigations (cached input is nearly free) |
| `nous-mimo-flash` | Xiaomi MiMo V2.6 Flash | cheap chores and quick reads of large inputs |
| `nous-qwen-flash` | Qwen3.8 Flash | cheap routine coding, a quick look from another family |
| `nous-qwen-max` | Qwen4 Max | harder coding and second opinions from another family |
| `nous-glm54` | Z.ai GLM 5.4 | long-horizon coding, a different-family opinion |
| `nous-glm53` | Z.ai GLM 5.3 | the same, cheaper |
| `nous-glm53-flash` | Z.ai GLM 5.3 Flash | cheap routine coding and chores |
| `nous-gemini-neon-med`, `-high`, `-xhigh` | Google Gemini 4 Neon at medium, high or extra-high effort | reviews of plans, diffs and conclusions, hard design questions |
| `nous-gemini-hydrogen-med`, `-high` | Google Gemini 4 Hydrogen at medium or high effort | routine work and second opinions from Google's family, at half Neon's price |

The GLM profiles used to be called `nous-glm` and `nous-glm-flash`; `run` still accepts those names.
`nous-gemini-argon` was retired; `run` refuses it and names Neon instead.

Put your Nous API key alone in `~/.claude/delegate/nous-api-key.txt` (`nous_api_key_file`). Each job gets its own Kimi
home folder inside its job folder whose `config.toml` names Nous Portal as a provider and reads the key from the
`NOUS_API_KEY` environment variable; the runner sets that variable for the CLI process only, so the key is never
written into the CLI's config, the job folder or a log, and your own Kimi setup is not touched. Follow-ups (`--resume`)
continue in the same Kimi home.

Spend is measured, not guessed: the Kimi CLI records the tokens of every model call in its session files, and the
runner prices them with the Portal's live per-token prices (read from its public model list when the job starts,
including the cheaper cached-input price). A free promotion (a `:free` model that Nous Portal offers for a while) is metered the same way at its live price of $0, so it adds nothing to the month; the monthly budget does not stop it while the live price list says it is free. If that list cannot be read, it is counted at the paid model's prices. It checks every 5 seconds and stops the job when it passes its cap, which is
`nous_max_usd_per_job` (default $3) unless `--max-usd` sets another; a job can end slightly over the cap by the cost of
its last model call. Finished jobs go into `nous-ledger.jsonl`, `board`, the feed and the digest show the month's
total, and with `nous_monthly_usd` set, `run` refuses new Nous jobs once the month's spend reaches it. That budget
counts only the relay's own jobs, so the account can run dry first (other use of the same account): when Nous Portal
answers 402 (Payment Required), the job's report starts with `NOUS CREDITS USED UP`, and `run` holds new paid Nous jobs
before they start, saying when and in which job it happened. `board` says so on its Nous line. After a top-up,
`python delegate.py nous-credit --clear` lets them start again; the hold also ends on the day the account's credit
renews, `nous_credit_renew_day` (default 1; if the account is still empty, the next job's 402 records it again). Free promotions still start. Like the other
Kimi profiles, these run without a sandbox: `read` and `write` are instructions, not enforced limits.

## Free models from xKiro

[xKiro](https://xkiro.com) is another OpenAI-compatible gateway. Only models it offers free of charge have profiles;
they run through the Kimi CLI exactly like the Nous models, each job in a Kimi home of its own with the pre-run guard.

| Profile | Model | Good for |
|---|---|---|
| `xkiro-qwen-max` | Qwen3.7 Max Free | routine and medium coding, second opinions |
| `xkiro-muse-ember` | Meta Muse Ember 1.1 Free | a family not otherwise used, on trial |

Put your xKiro API key alone in `~/.claude/delegate/xkiro-api-key.txt` (`xkiro_api_key_file`). Free models cost no
money: they use the account's daily free-model token quota and then any bonus tokens. So instead of a spend cap each
job has a token cap, `xkiro_max_tokens_per_job` (default 3,000,000, counting prompt, cached prompt and output tokens)
unless `run --max-tokens N` sets another; it is checked every 5 seconds like the Nous cap. Before a job is made, `run`
reads xKiro's public model list and refuses the job unless the model is listed there at $0, so a model that stops
being free never runs up a charge. Finished jobs go into `xkiro-ledger.jsonl`, and `board` and the digest show the
month's tokens (`XKIRO: 2.4M tokens this month on free models`). Only models whose id ends in `:free` work on xKiro's
Free plan: those ending in `-free` (DeepSeek V4.1 Flash, GLM 5.3 Flash) answered 403 "subscription plan only" although
the list marks them free, so `xkiro-deepseek-flash` and `xkiro-glm53-flash` were retired. Some `:free` models fail on real jobs anyway: with the
bridge's prompts xKiro turned every tool call of Qwen3.8 Max and Qwen3 Coder Plus into a reply saying it could not run
them, so `xkiro-qwen-coder` was retired and `xkiro-qwen-max` runs Qwen3.7 Max, which made clean calls. Try a new
xKiro model on a real tool-using job before relying on it: a short test prompt can pass where a real one fails. xKiro forwards prompts to each model's own provider;
read its terms before sending private work.

## Claude via prepaid API credits

Install Claude Code, create an API key in the [Claude Console](https://platform.claude.com/settings/keys), and set a
workspace spend limit there. Save only the key on one line to `~/.claude/delegate/anthropic-api-key.txt` (Windows:
`%USERPROFILE%/.claude/delegate/anthropic-api-key.txt`). Restrict access to the file. The relay never creates it;
`claude_api_key_file` in local config overrides its path. `DELEGATE_CLAUDE` selects the CLI executable.

Before a Claude API job is created, `run` checks that the Claude CLI can be found and started (`claude --version`, run
without any credentials) and refuses with the fix if not. The CLI version is recorded with the job. Whether a model
needs a newer CLI is only known when the job runs; if it fails for that reason, its report adds a `FIX:` line saying
to update Claude Code. Each report also shows `APPROVAL RECORDED: <the approval note>`.

In `write` mode a Claude API worker may edit files in the working directory, its `--add-dir` folders and its own progress-notes folder, and run the bridge's own worker commands (`phase`, `ask`, `check`, `lease`, `release`), but no other shell command: builds, tests, git and scripts are refused, because there is nobody to approve them. The owner can allow more with Claude Code permission rules in `claude_api_allowed_tools` (for example `"Bash(git:*)"`). A job whose commands keep being refused is stopped after `claude_api_max_denials` refusals (default 3), with a `FIX:` saying to send it again with `--mode full` (owner's approval) or to allow the commands. Relays do not choose `full` themselves: when a brief needs commands and nobody asked for `full`, the relay replies that it does instead of starting the job.

The owner must approve **each specific run, including follow-ups**. Relay agents copy that approval note into
`--approved`; they must never invent approval.

```sh
python delegate.py run claude-api-sonnet --prompt-file brief.md --cwd /path/to/project --mode write --approved "Sam / 2026-10-13 / implement parser" --max-usd 2
python delegate.py spend -n 5
```

Profiles use `claude-opus-5-5`, `claude-sonnet-5-5`, and `claude-haiku-5-5`. Model availability and effort support
depend on the installed CLI and account. Effort uses `CLAUDE_CODE_EFFORT_LEVEL`; older CLIs may ignore it.

The key is read from the file and put only in the child environment. Missing or empty files refuse the run with no
subscription fallback. The runner strips alternative credentials, cloud-provider routing and custom API endpoints, uses
`~/.claude/delegate/claude-api-home` for isolated settings and session history, disables user/project/local settings
and hooks, and requires the init event's `apiKeySource` to equal `ANTHROPIC_API_KEY`. A different or missing source
stops the child. Never sign in to that isolated home or place secrets there. Managed machine policies can still apply.
See [authentication](https://code.claude.com/docs/en/authentication) and the
[CLI reference](https://code.claude.com/docs/en/cli-reference).

MCP is empty by default with `--strict-mcp-config`. To load a server named `docs`, set `claude_api_mcp_allow` to
`["docs"]` and provide its Claude MCP definition in `claude_api_mcp_servers.docs`. No MCP servers or credentials are
copied from the owner's Claude settings.

`--max-usd` passes Claude's `--max-budget-usd` and stops the child when a reported `total_cost_usd` exceeds the cap.
Cost is generally reported at the final result; checks cannot prevent an in-flight request from overshooting.
Interrupted jobs may have unknown or partial spend. Console billing is authoritative. Feed cards, status and reports
show reported cost. Each finished job appends one line to `~/.claude/delegate/claude-api-ledger.jsonl`: job, approval,
model, start/end, status, cost and token usage. `spend` totals known costs and counts unknown costs; `board` and the
pages show the month's total against `claude_api_monthly_usd`. Child stdout/stderr is redacted before relay storage.
Tests make no real API calls. Claude API jobs are never resumed automatically and keep the plain time limit.

## Google Antigravity

Install the [Antigravity CLI](https://antigravity.google/docs/cli/headless/) (`agy`) and sign in with your Google account.
The bridge finds it through `DELEGATE_AGY`, then `agy` on PATH, then the default Windows install
(`%LOCALAPPDATA%/agy/bin/agy.exe`). It runs the unmodified CLI in print mode, as Google allows for other harnesses,
and never reads or copies its sign-in tokens. `run` refuses before creating a job if the CLI cannot be found.

| Profile | Model | Plan |
|---|---|---|
| `agy-hydrogen` | `gemini-4-hydrogen-high` | free |
| `agy-neon-high` | `gemini-4-neon-high` | Google AI Pro or Ultra |
| `agy-neon-xhigh` | `gemini-4-neon-xhigh` | Google AI Pro or Ultra |
| `agy-carbon` | `gemini-4-carbon-high` | Google AI Pro or Ultra |
| `agy-orchestrator` | `gemini-pro-orchestrator-neon` | Google AI Pro or Ultra |

Antigravity's free plan has only Gemini 4 Hydrogen, with a weekly quota; `agy usage` shows what is left and when it
resets, and `agy --print=/model` lists the models your plan has. Jobs use that quota, not money, so they take no
`--approved` or `--max-usd`. A model your plan lacks fails when the job runs. The profiles' `plan` field says which
plan each needs; these are configured IDs, not proof of availability. The free quota is small: in testing, each short
job used a few percent of the week's quota, because every job's prompt carries the bridge's rules.

The prompt goes to agy on stdin as one stream-json message, and its events come back as stream-json: tool calls,
the worker's text, questions (`ask`), stages and slots show on the board and the pages like any other worker's.
`--resume <job>` continues the same Antigravity conversation.

Modes:

- `read` and `write` run agy's `auto` mode inside its sandbox (`--sandbox`; on Windows it needs Windows 11 24H2 or
  later). Auto mode approves edits and commands agy judges safe and reversible. `read` also denies writes to the
  working directory and `--add-dir` folders, so the worker can run commands to look around but cannot change the
  project. (agy's own plan mode cannot run commands at all, so it is not used.) Sandboxed commands have no network
  access, so downloads, package installs and `git fetch` fail there.
- Google documents auto mode and the sandbox for Windows personal accounts only; they are not available on Windows 10,
  earlier Windows 11 builds, Linux and some containers, or for business accounts. How `read` and `write` jobs behave
  there has not been tested.
- `--agy-mode accept-edits` (only with `--mode write`) runs agy's `accept-edits` mode instead: edits, but no
  commands.
- `full` passes `--dangerously-skip-permissions`: every tool call is approved and there is no sandbox. Like `full`
  everywhere, only with the owner's say-so. Unlike Kimi jobs, what a `full` agy job wrote is not read back afterwards.

The sandbox hides your user-profile folders, so each job passes session-only permission rules (`--settings`): it may
write its own job folder (questions, answers, its temp folder) and its progress-notes folder, plus its `--add-dir`
folders in `write`, and it may read the bridge's folder and `config.json`, so `phase`, `ask`, `check`, `lease` and
`release` run inside the sandbox. A sandboxed worker cannot write the lease file, so its runner takes and returns
slots for it, as for Codex ([SLOTS](SLOTS.md)).

Headless runs cannot ask anyone to approve a tool call. When agy refuses one it ends the turn there with an empty
answer; the bridge marks the job failed and reports `Antigravity refused: <what>` with a `FIX:` line (send it again
with `--mode write`, or `full` with the owner's approval). agy's `command(...)` allow rules are ignored on Windows
except `command(*)` ([agy issue 619](https://github.com/google-antigravity/antigravity-cli/issues/619)), so single
commands cannot be allowed one by one there.

To use the relay from inside Antigravity rather than as a worker, see [ANTIGRAVITY](ANTIGRAVITY.md).

## Access modes

| Backend | `read` | `write` (default) | `full` |
|---|---|---|---|
| Codex | read-only sandbox | workspace-write sandbox for the working directory, `--add-dir` folders and the progress folder, with network | bypasses sandbox and approval prompts; only when explicitly authorised |
| Kimi and Nous | instruction only | instruction only | instruction only |
| Claude API | plan mode | acceptEdits for the working directory, authorised `--add-dir` folders and the progress folder; no shell commands but the bridge's own and those in `claude_api_allowed_tools` | bypassPermissions |
| Antigravity | auto mode in agy's sandbox, writes to the working directory and `--add-dir` folders denied | auto mode in agy's sandbox (or `--agy-mode accept-edits`) | `--dangerously-skip-permissions`, no sandbox |

- Kimi's prompt mode runs without approvals or sandbox enforcement. Its `read` and `write` modes are instructions in
  the brief, not filesystem protection; writes outside the job's folders are flagged afterwards
  ([CLI](CLI.md#checked-results-and-guard-flags)). On Windows each Kimi or Nous worker runs in a job object of its own,
  so cancelling it, a time-out, or the end of the job also stops everything it started in the background
  ([INTERNALS](INTERNALS.md#the-detached-runner)).
- Claude API modes are tool permissions, not an operating-system sandbox; headless shell commands needing approval may
  be denied.
- In Codex read mode, progress-file writes may be blocked; activity is still logged.
- Every brief instructs the worker not to commit, push, publish, send, launch games or drive the desktop unless the
  brief explicitly requests it. These instructions are not a network security boundary. Always state your constraints
  and review the returned work.
- Relays return reports without checking the worker's claims beyond the automatic checks. CLI calls may consume
  provider quota or incur costs under your account.

## The relay agents

All forty-two relay variants come from one template:

| Agent tool name | Delegate profile | Effort |
|---|---|---|
| `gpt-astra-med` | `gpt-astra-med` | medium |
| `gpt-astra-high` | `gpt-astra-high` | high |
| `gpt-astra-xhigh` | `gpt-astra-xhigh` | xhigh |
| `gpt-sol-med` | `gpt-sol-med` | medium |
| `gpt-sol-high` | `gpt-sol-med` | high override |
| `gpt-sol-xhigh` | `gpt-sol-med` | xhigh override |
| `gpt-sol62-med` | `gpt-sol62-med` | medium |
| `gpt-sol62-high` | `gpt-sol62-high` | high |
| `gpt-sol62-xhigh` | `gpt-sol62-xhigh` | xhigh |
| `gpt-astra62-med` | `gpt-astra62-med` | medium |
| `gpt-astra62-high` | `gpt-astra62-high` | high |
| `gpt-astra63-med` | `gpt-astra63-med` | medium |
| `gpt-astra63-high` | `gpt-astra63-high` | high |
| `gpt-astra63-xhigh` | `gpt-astra63-xhigh` | xhigh |
| `gpt-luna-med` | `gpt-luna-med` | medium |
| `gpt-luna-high` | `gpt-luna-high` | high |
| `kimi-k28` | `kimi-k28` | max |
| `kimi-k3` | `kimi-k3` | high |
| `kimi-k31-pro` | `kimi-k31-pro` | max |
| `claude-api-opus` | `claude-api-opus` | high |
| `claude-api-opus-med` | `claude-api-opus-med` | medium |
| `claude-api-sonnet` | `claude-api-sonnet` | high |
| `claude-api-haiku` | `claude-api-haiku` | medium |
| `nous-deepseek-flash` | `nous-deepseek-flash` | high |
| `nous-deepseek-flash-1214` | `nous-deepseek-flash-1214` | high |
| `nous-mimo-pro` | `nous-mimo-pro` | default |
| `nous-mimo-flash` | `nous-mimo-flash` | default |
| `nous-qwen-flash` | `nous-qwen-flash` | default |
| `nous-qwen-max` | `nous-qwen-max` | high |
| `nous-glm54` | `nous-glm54` | high |
| `nous-glm53` | `nous-glm53` | high |
| `nous-glm53-flash` | `nous-glm53-flash` | high |
| `nous-gemini-neon-med` | `nous-gemini-neon-med` | medium |
| `nous-gemini-neon-high` | `nous-gemini-neon-high` | high |
| `nous-gemini-neon-xhigh` | `nous-gemini-neon-xhigh` | xhigh |
| `nous-gemini-hydrogen-med` | `nous-gemini-hydrogen-med` | medium |
| `nous-gemini-hydrogen-high` | `nous-gemini-hydrogen-high` | high |
| `agy-hydrogen` | `agy-hydrogen` | high |
| `agy-neon-high` | `agy-neon-high` | high |
| `agy-neon-xhigh` | `agy-neon-xhigh` | xhigh |
| `agy-carbon` | `agy-carbon` | high |
| `agy-orchestrator` | `agy-orchestrator` | high |

Retired profiles (`gpt-terra-med`, `gpt-terra-high`, `nous-gemini-argon`, `nous-deepseek-pro`, `nous-qwen-max-free`)
are refused by `run` with the name to use instead; their finished jobs stay readable, and the Nous price table keeps
their models so old spend is still counted right. `nous-deepseek-pro` went on 2026-12-30: in side-by-side runs it cost
more and took longer than `nous-deepseek-flash` for the same result. `nous-qwen-max-free` went the same day: its free
promotion ended, and Nous Portal has answered 404 for it since 2026-12-28. Plugin installs prefix the relays with `agent-relay-feed:`. These labels are configured profiles, not promises of model
availability; check `profiles` before the first delegation. How to install them is in [INSTALL](INSTALL.md).

## Adding a profile

Edit `PROFILES` near the top of `delegate.py` to change provider model IDs or add a direct-CLI profile. Each entry needs
`backend` (`codex`, `kimi`, `claude-api` or `agy`), `model`, `effort` and a display `label`. For example:

```python
"reviewer": dict(backend="codex", model="your-model-id", effort="high", label="Reviewer (high)")
```

To expose it as a relay in Claude Code, add `dict(name="reviewer", profile="reviewer")` to `install_agents.py`'s
`SPECS`, then rerun the installer. For the plugin, run `python build_plugin.py` and include the regenerated `agents/`
files. A spec may set `effort` to use one profile with a different effort, as `gpt-sol-high` does. Model IDs and
supported effort values depend on your backend and account; the bridge passes them through.
