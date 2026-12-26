# Internals

[Back to the README](../README.md)

How the bridge works under the commands. None of this is needed to use it.

## Where jobs are kept

`~/.claude/delegate/agents/<profile>/` contains `progress/<job_id>.md`, `activity/<job_id>.log`,
`reports/<job_id>.md` and `latest-report.md`. `~/.claude/delegate/jobs/<job_id>/` contains the prompt, metadata,
command, events, stderr, result and status, plus `journal.jsonl` (stages, questions, answers and the final state),
`result.json` (the result block and its checked claims), `tmp/` (the worker's own temp folder) and, for `bg` jobs,
`output.log`. The high-effort Sol relay uses
the `gpt-sol-med` folder because that is its delegate profile. `DELEGATE_JOBS_DIR` and `DELEGATE_AGENTS_DIR` can
override the two storage roots.

Next to them in `~/.claude/delegate/`: `config.json` (yours, optional), `leases.json` (slots, under a lock file),
`baselines/` (saved shared state), `reviewed.json` (the reviewed marks), `inbox/` (briefs written by relay agents),
`agent-overrides.json` (descriptions kept by the installer) and the spend ledgers `claude-api-ledger.jsonl` and
`nous-ledger.jsonl`. `prune.json` (when the last prune ran and what it did), `prune.log` (one line per job it
deleted or emptied), `prune.lock` (while one runs), `plan.json` (the plan board's cards and the last 500 changes, written under `plan.lock`) and `pruning/` (a deleted job's folder is moved there first, so an
interrupted prune never leaves half a job on the board; the next prune finishes it) belong to `prune`. `mail/` holds messages between sessions: `<id>.json`, and beside it one file each for read, replied
and reply read, so no lock is needed. Three small caches keep `board` cheap; deleting any of them only costs the next call some time:
`codex-sessions-cache.json` (the Codex session of each finished job), `claude-notices-cache.json` (how far each Claude
Code session transcript has been read for stopped subagents) and `cpu-samples.json` (recent CPU times of compilers). The source filenames and this storage layout stay unchanged for compatibility.

## The detached runner

Every job runs in a runner process of its own, so a job outlives the call that started it, and the caller's session
ending does not stop it.

On Windows the runner must not stay inside the caller's Windows job object or under the caller's process tree, or
tearing either down would kill it: Claude Code's tool processes run in a job that refuses breakaway, and a runner that
breaks away from a job is still the child of the `run` that started it, so stopping that `run` (a `timeout` around it,
a tool call that is cut off) once stopped the job's worker too. So `run` first uses WMI (`Win32_Process.Create`) to
start the small `detach.py`, which WMI creates hidden in your desktop session, outside the job and with no link to the
caller, and tries breakaway only if WMI fails. It connects back to `run` over an authenticated named pipe, receives the runner's command and the
caller's full environment in memory (nothing is written to disk), and starts the runner as its own child, so the runner
sees exactly the environment it would have had. `detach_via_wmi: false` turns that off (breakaway is then tried
first). Only if both fail does the runner start inside the job, and the report warns about it. `detach.txt` in the job folder records which way was used.
On macOS and Linux the runner starts a new session.

The runner starts the worker in a process group of its own, and stops the whole group on cancel, a time-out, the
spend cap or its own crash. On Windows it never stops "the tree" by number (`taskkill /T`): parent numbers are given
out again, and a program of the owner's whose long-gone parent had a number a job's process got later would be
stopped with it. The runner ends the worker and only the processes proven to be its own, those that name one of them
as parent AND started after it, each checked and ended through its own handle (`procinfo.end_family`); any process
that names one as parent but cannot be proven its own keeps running and is named in the job's report. A process
whose parent has exited drops out of that tree, so a game a worker started with `nohup ... &` from a shell that then
ended would survive. Kimi and Nous workers,
which have no sandbox, therefore run in a Windows job object of their own (`workerjob.py`): the runner starts the worker
suspended, puts it in the job and only then lets it run, and every process it starts stays in the job. Stopping the
worker ends the job, and so does the end of the job: whatever the worker left running is stopped, and the activity log
says `bridge: stopped N processes the worker left running`. The job refuses breakaway (Git Bash asks to break away from
any job that allows it), so the bridge's own `run` and `bg` from inside a worker start through WMI, as they do from
inside Claude Code. If Windows refuses the job object, the worker runs as before.

## How stages and commands are read

The worker-side commands (`phase`, `ask`, `check`, `lease`, `release`) need no write access. The command itself does
little: the runner reads the stage name, the question or the slot out of the worker's own command stream (the events
its CLI writes), so it works in a read-only sandbox and even when the command fails. For Claude Code subagents the feed
reads the same commands out of their transcripts. A sandboxed Codex worker cannot write the lease file, so its runner
takes and returns slots for it and leaves the reason for a refusal where the worker's own `lease` command can read it.

## Where alerts and releases come from

A relay job's runner sends its alerts, releases its slots, puts back shared state if it was the last holder, and
releases queued jobs when it ends. Claude Code subagents have no runner, so those duties fall to whatever is running:
`wait --any` and the feed server's watcher thread release queued jobs and restore shared state, and the feed server
sends subagent alerts.

## Native Codex reader

`codex_agents.py` discovers JSONL rollouts under the configured sessions root. It reads whole complete lines (including long metadata), retains the offset before a partial line and resets on file replacement/truncation. It keeps only allowlisted metadata, synthetic summaries and hashed command identities for loop detection. `session_meta.source.subagent.thread_spawn` supplies parent/depth information; other internal subagent sources are excluded. Session UUIDs deduplicate copied files, and relay status session IDs suppress duplicate top-level cards.

`native_agents.py` combines incremental Claude and Codex readers for CLI watching. The feed maintains its own persistent readers. Tests override both roots before discovery so they cannot read real transcripts. Current `item_completed` tool records take precedence over legacy response-item calls; cumulative usage reports are not added twice. The Codex reader intentionally does not ingest result blocks or serve rollout data as evidence.
