# Command reference

[Back to the README](../README.md)

Run `delegate.py` from the checkout, or give its absolute path from anywhere else. Use `python3` if that is your
Python 3 command.

- [Starting and following jobs](#starting-and-following-jobs)
- [Stages and the board](#stages-and-the-board)
- [One wake-up per outcome](#one-wake-up-per-outcome)
- [Queues and automatic resume](#queues-and-automatic-resume)
- [Talking to a running job](#talking-to-a-running-job)
- [Time limits](#time-limits)
- [Checked results and guard flags](#checked-results-and-guard-flags)
- [Long commands: `bg`](#long-commands-bg)
- [Screenshots with a record: `capture`](#screenshots-with-a-record-capture)
- [Writing a file: `save`](#writing-a-file-save)
- [Spend and the digest](#spend-and-the-digest)
- [Watching in a terminal](#watching-in-a-terminal)

Slots (`lease`, `release`, `slots`, and quiet windows with `lease quiet`) are in [SLOTS](SLOTS.md); the feed server is in [FEED](FEED.md).

## Starting and following jobs

```sh
python delegate.py profiles
python delegate.py run gpt-astra-high --prompt-file brief.md --cwd /path/to/project --mode read
python delegate.py run gpt-sol-med --effort high --prompt-file brief.md --cwd /path/to/project --mode write
python delegate.py wait <job_id>
python delegate.py status <job_id>
python delegate.py run gpt-sol-med --resume <job_id> --prompt-file followup.md
python delegate.py list
python delegate.py cancel <job_id>
```

- `--mode` is `read`, `write` (the default) or `full`; what each means depends on the backend
  ([BACKENDS](BACKENDS.md#access-modes)).
- On Windows, pass your project directory as `--cwd`; forward slashes are accepted.
- `run` and `wait` return after at most 540 seconds by default (`--wait SECONDS`). A `STATUS: running` job continues
  in the background: keep calling `wait` rather than starting a duplicate. When calling through Claude's Bash tool,
  give the tool a timeout of 600000 milliseconds. `run ... --wait 0` returns at once.
- Jobs have a default time limit of 180 minutes (`--max-minutes N`).
- Each worker gets a temp folder of its own: `TEMP`, `TMP` and `TMPDIR` point to `tmp` in its job folder, so it can
  delete its own scratch files. Whatever it leaves there is listed as `TEMP LEFT: <files> (<size>) in <folder>` in its
  report. A Codex job in `read` mode keeps the usual temp folder, because its sandbox could not write the job's.
- `--name "Trace the crash"` gives a job a readable title; it is what the board, the feed and alerts show.
- `--preamble FILE` prepends a brief or role file and may be repeated. `--add-dir DIR` adds permitted write
  directories and may be repeated. `--prompt-file -` reads stdin. `--effort VALUE` overrides the profile default.
- `--resume <job_id>` needs a previous job with a session ID and the same backend; it inherits the previous working
  directory unless `--cwd` overrides it.
- Claude API jobs also take `--approved "<who / when / why>"` and `--max-usd N`; Nous jobs take `--max-usd N`, and
  xKiro jobs `--max-tokens N`
  ([BACKENDS](BACKENDS.md)).
- Antigravity (`agy-*`) jobs in `--mode write` take `--agy-mode accept-edits` for edits without commands instead of
  the default `auto` ([BACKENDS](BACKENDS.md#google-antigravity)).
- `lease` takes `--gib N`, `--vram-gib N` and `--floor N` for a resource with a memory floor
  ([SLOTS](SLOTS.md#memory-floors)).
- Codex jobs take `--mcp <server>` (repeatable) to switch on one MCP server from your Codex config for that job only.
  Only servers listed in `codex_mcp_on_request` are accepted; a follow-up with `--resume` keeps the servers its
  session started with ([BACKENDS](BACKENDS.md)).
- While a quiet window is held, a new Codex job waits in the queue until it ends (`QUEUED: ... starts when the quiet
  window held by <holder> ends`), so a timing run is not slowed by a Codex start. `--ignore-quiet` starts it at once;
  jobs started by the job that holds the window, and jobs of other backends, are not held back
  ([SLOTS](SLOTS.md#quiet-windows)). It starts once the window ends, whether it is given back or runs out by itself:
  while a job is queued, a small detached watcher (`_queue_watch`) sleeps until the window's end, starts what is
  free to start, and ends when the queue is empty.

## Stages and the board

```sh
python delegate.py board               # one line per running agent: stage, time, last activity
```

Every job's prompt asks the worker to run `delegate.py phase "<stage name>"` whenever it starts a new stage. Stages are
kept in the job's `journal.jsonl` beside `started` and the final state, and appear on the feed and in `board`. Claude
Code subagents show a stage too if their brief tells them to run the same command. (How the stage reaches the bridge
from a read-only sandbox is in [INTERNALS](INTERNALS.md#how-stages-and-commands-are-read).)

`board` is the cheap answer to "how is it going?": running relay jobs and Claude Code subagents on one line each, then
queued jobs, slots, spend and recent outcomes. A finished job with flagged claims lists up to three `FLAG:` lines
under it, with the `status` command for the rest. It also lists subagents cut off by a connection error, with the step
that resumes them ([FEED](FEED.md#claude-code-subagents)).

Several sessions may poll it, so it keeps its cost down: it reads the process list straight from Windows rather than
through PowerShell, skips the claim checks of finished Claude Code subagents (the feed and `wait --any` still run them),
and keeps small caches in `~/.claude/delegate/` that later calls carry on from ([INTERNALS](INTERNALS.md#where-jobs-are-kept)).
It also starts queued jobs that are free to start, such as Codex jobs held back by a quiet window that has run out.

## One wake-up per outcome

```sh
python delegate.py wait --any --wait 43200
```

`wait --any` returns when any job ends (done, failed, timeout, cancelled or lost), when a worker asks a question, or
when a Claude Code subagent is cut off by a connection error, and prints what happened. Each outcome is reported once:
a job whose result was already shown by `run`, `wait` or `status` is not reported again, and jobs that ended between
two calls are picked up by the next one. It also keeps waiting while Claude Code subagents are running, and returns
`NOTHING RUNNING` when nothing is left. A supervising session can therefore start jobs with `run ... --wait 0` and keep
a single background `wait --any` as its only wake-up.

While an agent is waiting on one job in the foreground with `wait <job_id>`, that outcome is its to read: `wait --any`
does not also report it, unless that agent stops coming back for 90 seconds.

When more than one session supervises jobs on the same machine, each names itself: `run ... --owner <name>` marks a
job as that session's, and `wait --any --owner <name>` reports only those jobs' outcomes and questions. A plain
`wait --any` reports only jobs that have no owner, so no session takes another's news. `DELEGATE_OWNER` sets the name
for both commands when the flag is not given, and a follow-up with `--resume` keeps its first job's owner. `board`
shows the owner beside each running job (`(for <name>)`). Claude Code subagents are not tied to an owner and are
reported as before.

### Messages between sessions

```sh
python delegate.py message --to supervisor --from reviewer "Is the build slot free after your run?"
python delegate.py reply <message_id> "Yes, in about ten minutes."
python delegate.py mail                             # who is waiting for messages, and the latest ones
python delegate.py mail <message_id> --wait 240     # one message and its reply
python delegate.py wait --any --owner supervisor --listen --wait 43200
```

Any session or program on this computer can write to the session that waits under a name. `wait --any --owner <name>`
returns with each message to that name once, and with each answer to a message sent under it; a plain `wait --any` never
takes messages. `--listen` keeps it waiting for them when no job is running. `message` says whether the name is being
waited under now, and points out a name no recent job has used; unread messages show on `board` for a week.
`--file F` (or `-`) reads the text from a file, which avoids shell quoting, and `message --wait N` also waits for the
reply. A message has one reply; write a new message to go on.

The sender is `--from`, else `DELEGATE_OWNER`, else `codex` inside Codex. A worker always signs with its job id. Names
are not proof of anything: the text is shown with every line marked `|`, as another agent's words that approve nothing.
[CODEX](CODEX.md) describes writing to a Claude session from Codex.

## Queues and automatic resume

```sh
python delegate.py run gpt-sol-med --prompt-file next.md --cwd /work/repo --after <job_id> --wait 0
python delegate.py run gpt-luna-high --prompt-file gates.md --after <job_id> --after agent-<id> --after-ok --wait 0
```

`--after` creates the job but holds it as `queued` until every job it names has ended; it then starts on its own. A
dependency is a relay job id, or `agent-<id>` (as shown on the feed) for a Claude Code subagent. With `--after-ok` the
job starts only if they all ended successfully (done, and not a `fail` or `blocked` verdict); otherwise it is cancelled
with the reason, and an alert is sent. Queued jobs are stored on disk like any other job, so the plan survives the
supervising session losing its memory: `board` lists them with what they wait for, and `cancel <job_id>` removes one.
They are released when a relay job ends, when a quiet window is given back, by a running `wait --any`, and by the
queue watcher, which runs only while something is queued and looks again within 15 seconds to 5 minutes (when a quiet
window ends, at the latest). No more than `queue_max_running` relay jobs (default 3) may be running when a queued job is
released. That count includes jobs started directly, which never wait for it.

A relay job that fails with a connection error (a dropped stream, a certificate or network error, a 502/503/504) is
resumed once automatically, as a new job on the same session with the same name; the failed job's report says
`AUTO-RESUMED AS` and jobs queued behind it wait for the resumed one. `auto_resume` sets how many times (default 1, `0`
turns it off). Claude API jobs are never resumed this way, because each of their runs needs its own approval, and
Claude Code subagents cannot be resumed from outside.

## Talking to a running job

```sh
python delegate.py tell <job_id> "The staging database is read-only today"
python delegate.py answer <job_id> "Yes, keep the old format behind a flag"
```

`tell` queues a message for a running job. The worker reads it the next time it names a stage (the `phase` command
prints waiting messages), so delivery is at its next stage change, not instant. `board` shows how many messages are
still unread.

A worker that reaches a decision it should not make alone runs `delegate.py ask --job <id> "<question>"`, which waits
for the reply. The question appears on the feed and in `board` (shortened there, with the `status` command that
shows all of it), and `wait --any` returns with it in full (once per question)
and the `answer` command to use. `answer` lets the worker continue with your reply; the job is not ended and not
restarted. One `ask` waits `ask_wait_seconds` (default 240) and then tells the worker to run it again, so the wait
survives the agent's own command time limit. Time spent waiting for an answer does not count against `--max-minutes`
(Codex and Kimi jobs). Workers can also run `delegate.py check --job <id>` to read new messages without naming a stage.

Workers in a read-only sandbox cannot record which messages they have seen, so they are shown every message each time;
elsewhere only new ones are shown. All of this applies to relay jobs: Claude Code subagents are messaged with Claude
Code's own tools. With `feed_pin` set, the same answer and message boxes are on the feed pages
([FEED](FEED.md#answering-from-the-pages)).

## Time limits

**Wrap-up warning.** `checkpoint_minutes` (default 10) before a job's `--max-minutes` limit, its runner tells the worker
to stop starting new work, save or commit what it has, release its slots and write its report. Workers read messages
when they change stage, so if the warning is still unread at the limit the job gets one more window of the same length
before it is stopped. `0` turns the warning off. (Claude API jobs keep the plain limit.)

Giving way to the machine's owner is described in [SLOTS](SLOTS.md#giving-way-to-the-owner).

## Checked results and guard flags

Every job is asked to end its final report with a fenced `result` block: a verdict (`pass`, `fail`, `partial`,
`blocked`), a one-line summary, commits (repo, branch, head), uncommitted files, checks with their results, evidence
files, open items, cleanup, and items for the owner. `python delegate.py result-format` prints the format, for briefs
of agents that are not relay jobs. When the job ends the runner reads that block and checks what a machine can check:
each commit exists and its branch points at it, the repo has no uncommitted changes, each file and evidence file
exists, is not empty and is not older than the job, an image is the pixel size it is said to be, and a `pass` verdict
is not contradicted by a failed check or an open item.

`wait`, `wait --any` and `status` print this first, before the full report:

```
VERDICT: pass  |  CLAIMS CHECKED: 6 ok, 1 FLAGGED
SUMMARY: Borderless 4K fix on fix/borderless, gates green.
  FLAG: image is 1920x1080, NOT the claimed 3840x2160: /work/shots/menu.png
  COMMIT: 3f2a9c1d07 on fix/borderless in /work/repo
  CHECKS: unit=pass (214 passed); live 4K=pass
  YOUR TURN: push the branch
```

`board` and the feed show the verdict and the number of flagged claims beside each finished job. The block and
findings are kept in the job folder as `result.json`. Commits a worker reports are also checked for attribution:
every brief tells workers to write no Co-Authored-By or Generated-with line, and a commit made during the job that has
one is flagged (`... commit(s) credit someone besides the owner ...`) so it can be amended before any push. These
checks catch missing, stale and mismatched things; they
cannot tell whether a screenshot shows the right window or whether a test was honest, so an unflagged result still
deserves a look at its evidence. A report with no block is shown as before, marked as having no verdict.
`python delegate.py reviewed <job_id>` marks a finished job as dealt with (`--undo` takes it back); see the review page
in [FEED](FEED.md#review-page).

**Guard flags.** When a job ends, its activity log is scanned for things that usually need the owner's say-so:
software installs (`pip install`, `npm install -g`, `winget install`, ...), commands that publish (`git push`,
`gh release|pr|issue create`, ...), and file changes in a read-only job. Each becomes a flag beside the verdict, with an
example command. It reports after the fact and cannot stop anything, and a brief may have allowed it, so a flag means
"check", not "wrong". `guard_patterns` adds rules; `guard_enabled: false` turns it off.

**Writes outside the job's folders (Kimi and Nous jobs).** These workers have no sandbox, so where they may write is
only an instruction. When such a job ends, its tool calls are read back and any file written or deleted outside the
job's working directory, its `--add-dir` folders, its own delegate job and agent folders, the worker program's own
folder and the system temp folder is flagged, with up to three paths and what wrote them:
`GUARD: wrote or deleted outside the job's folders (2 paths), e.g. d:/other/main.c (by the Edit tool); ...`. Paths
under `~/.claude` or `~/.kimi*` (Claude Code's, the bridge's and Kimi's settings, and other jobs' state) get a finding
of their own, listed first and in full: `GUARD: touched settings folders no job may change (~/.claude, ~/.kimi*): ...`;
every brief also tells workers to leave those folders alone. File tools
give exact paths. Shell commands are read by rule of thumb: absolute paths that follow a deleting, writing or moving
command, the destination of a copy, a redirect, `git -C <repo>` with a subcommand that changes the checkout, and
`delegate.py save` or `capture`. Reading elsewhere is never flagged. Relative paths, and paths a script builds while it
runs, are not seen, so no flag is not proof that nothing was touched. To allow a folder for one job, start it with
`--add-dir <folder>`; to allow one for every job (a shared save folder, say), list it in `guard_allow_dirs`.

**Deleting its own folders (every backend).** Deleting inside the working directory is allowed, but deleting the
working directory itself, one of its `--add-dir` folders, or a folder that holds one of them is flagged for any job:
`GUARD: deleted its own working folder or one that holds it: d:/work/task (`rm -rf /d/work/task`); ...`. It reads the
job's activity log the way a shell splits a command: a statement whose first word deletes (`rm`, `rmdir`, `del`, `rd`,
`Remove-Item`, `git worktree remove`), Python's `shutil.rmtree` with a literal path, the scripts given to
`powershell -Command`, `bash -c` and `cmd /c`, and `.` and `..` after a `cd` on the same line. Emptying a folder
(`dir/*`) and paths a script builds are not flagged.

**Stopped before they run (Nous jobs).** A Nous job's Kimi CLI asks the bridge before each tool call (a `PreToolUse`
hook, `preguard.py`, in the job's own Kimi home). A call the two checks above would flag is refused instead: a write,
move or delete outside the job's folders, anything under `~/.claude` or `~/.kimi*`, and deleting the job's own
working folder; in a `read` job, file tools may not write in the working directory either. The worker is told why
(`BLOCKED by the relay bridge before it ran: it would write or delete d:/other/main.c, outside the job's working
folder ...`) and to report or ask rather than find another way. The report lists it as
`GUARD: refused 1 tool call before it ran (nothing was changed by it), e.g. ...`. It sees what the checks above see:
paths a script builds are not, so the after-the-fact check stays. If the guard itself fails, the call runs.
`guard_block: false` turns it off. Kimi jobs on your own Kimi account do not get it, because that would mean changing
your Kimi settings.

**A job's temp folder.** A job's own temp folder stays after it ends, and the report says how much is in it
(`TEMP LEFT: ...`). `python delegate.py clean-tmp <job_id>` deletes it once the job has finished, and
`clean-tmp --finished` does so for every finished job. Links inside it (junctions, symbolic links) are removed without
touching what they point to.

## The plan board: `plan`

Planned work, in the order it should start, that anyone can see on the feed's `/queue` page
([FEED](FEED.md#plan-board)). Each card holds a title and whatever is known: the brief, the agent, the folder, the
shared resources it needs, notes on what was planned, designed or discussed, and links.

| Command | What it does |
|---|---|
| `plan` (or `plan list [--json]`) | What runs now (`RUNNING NOW`: a slot is held for the card, or its job runs), then the waiting cards in order, then the last started ones |
| `plan add "<title>" [--brief F] [--agent A] [--cwd D] [--needs build,game] [--notes T \| --notes-file F] [--link L]... [--owner NAME] [--session S] [--status T] [--at N]` | Add a card at the end, or at place N |
| `plan edit <card> [same fields] [--title T]` | Change a card |
| `plan show <card>` | One card with its notes, question and history |
| `plan edit <card> --group next\|later\|ideas` | Which group it is in; only cards in Next (the default) are offered |
| `plan edit <card> --waits-owner` (`--not-waiting-owner`) | Mark that it waits for the owner's decision; shown with the time it was set |
| `plan mine --session "<name>"` (or `plan --by <name> mine`) | That session's open cards, the longest untouched first, to bring up to date |
| `plan move <card> --to N` | Move a waiting card |
| `plan hold <card> [--undo]` | Keep it from starting; it keeps its place |
| `plan ask <card> "<question>"` | Ask the owner about it; the card is not offered again until they answer |
| `plan answer <card> "<answer>"` | Answer it; the answer goes to the card's owner session as mail |
| `plan status <card> "<a few words>" [--waits-owner]` | One line (up to 240 characters) on where it stands, shown in full on the card; no text clears it. A new status ends the waits-for-owner mark unless `--waits-owner` says it still waits |
| `plan start <card>` | A session has started on its own card: it moves to *Running* |
| `plan pause <card> ["<new status>"]` | It stopped for now (for the day, or until something else is done): it waits again in its place |
| `plan done <card> [--note N]` | Its work is finished: it shows under *Done* for 7 days and stays in the history. A card that runs as a job closes by itself; `plan done` closes it early once the job has ended, never while it runs |
| `plan unlink <card> [--why W]` | It was linked to the wrong job: it waits again, and the job is not touched |
| `plan drop <card> [--why W]` | Take it off the plan |
| `run <agent> ... --card <card>` | Start it: the job takes the card's title, and the card follows the job |

A **session card** (`--session "<name>"`) is work a session does itself rather than a relay job, such as a feature a
Claude Code session is building: it keeps its place in the order so everything planned is in one list, but it is never
offered, and its session moves it on with `plan start` and `plan done`. A card started with `run --card` follows its
job instead, and closes by itself once the job has ended and needs no look, or someone marked it reviewed (the bridge
does this whenever queued jobs are checked). A follow-up of that job (`run --resume`, or the automatic resume after a
connection error) takes the card over, so the card shows the newest result, and opens it again if it had closed; a
follow-up without `--name` keeps the name of the job it continues.

A card is named by its id (`c-...`), which `plan` lists. Its number is only its place at that moment: it changes when
another card starts, finishes or is moved, so a command that changes a card or starts a job from it refuses a number and
says which card has it now. Only `plan show` takes one (`2` or `#2`). `--by NAME` (before the
subcommand; default `$DELEGATE_OWNER`) is who the history says made the change. Nothing starts a card but `run --card`.
Whenever queued jobs are checked (a job ends, `wait --any`, `run`, a running feed), the bridge looks at the first card
that is neither held nor a session card: if a relay slot is free, no queued job waits, no quiet window is held and the resources the card needs
have a free slot, it sends the card's owner (`plan_owner` unless the card names one) a message with the `run` line that
starts it, at most once every 30 minutes.

**The automatic line.** `lease <resource> --card <id>` says which card the slot is for. A card may have several (a
game run with builds beside it). While any of them is held, the card shows `running now on the main PC (game, build)
since 02:27`, and on the queue page it sits under *Running* (its place in *Up next* is kept); once the last one is
released, runs out or its job ends, `last run on the main PC (game) 02:27 to 03:25`. The history notes only when the
card starts and stops running. A named holder (`--as`) that leases again without `--card` is linked to the open card
it last leased for, within a day, and told so before `GRANTED`; `--card none` leaves it out (and forgets it).

A status that says "today", "tonight", "tomorrow" or "this evening" gets a hint to write the date instead, since it is
wrong a day later; the queue page shows when each status was set. A done card shows the note given with `plan done`
(or "done, no result noted") instead of its last status. `board`, `slots` and the queue page also list slots held without a card
(`RUNNING WITHOUT A CARD: evening-run (second-pc, 4h 18m)`), leaving out jobs, which are on the board already. The machine is `machine_name` ([CONFIG](CONFIG.md#jobs)), or a remote slot's `remote`. The line is
the bridge's own, marked as automatic on the page, and never changes a status someone wrote. A card the lease cannot
be linked to only gets a note before `GRANTED`; the lease stands.

**What keeps itself true.** Nothing on the board stays only because someone forgot to take it back:
- a card that runs as a job closes when the job has ended and needs no look, or was reviewed (see above);
- a card being worked on (`plan start`) that has had no news for 2 hours (no new status, and no slot leased for it
  since; a slot held for it right now counts as news) goes back to waiting in its place, as `plan pause` would. The
  history says so, `plan` marks it `[MOVED BACK 14:05: NO NEWS]`, and `board` mentions it for 12 hours. If its work goes
  on, `plan start` brings it back;
- the waits-for-owner mark ends with the card's next news: a new status (unless it says `--waits-owner` again) or a
  slot leased for it. `plan` shows it as `[WAITS FOR THE OWNER since 04:11]`, the queue page as "waits for you since
  04:11", so an old mark looks old;
- what runs is listed first, under `RUNNING NOW`, as the queue page shows it under *Running*.

A card whose question is open is not offered. `board` shows how many cards wait, the first free card for a relay job
(the first one a relay job could take when a slot frees; nothing has started), and any open question.

## Old jobs: `prune` and `keep`

Job folders pile up: a worker's temp folder alone can hold gigabytes. `python delegate.py prune --days 7` lists what
pruning would do, and changes nothing; add `--list` to name every job, `--delete` to do it. A finished job
older than that is deleted unless something still needs it:

- it was marked with `python delegate.py keep <job_id>` (`keep <job_id> --undo` lets it go again): kept whole;
- a git repository or worktree sits inside it: kept whole, since its commits may exist nowhere else;
- a note points into its temp folder (`<job_id>/tmp/...`): kept whole;
- a newer job that is kept resumes it, directly or along a chain, or a note names it: its record (prompt, result,
  events) stays, and only its temp folder is emptied.

Notes are the `.md` and `.txt` files under `prune_note_dirs` ([CONFIG](CONFIG.md#jobs)). Jobs that have not finished, or
finished within the period, are never touched, and every job is checked again just before it is. Each one deleted or
emptied is a line in `~/.claude/delegate/prune.log`. With `job_retention_days` set, `run` starts this once a day in
the background (never while a quiet window is held); the report files under `agents/<profile>/` stay.

## Long commands: `bg`

An agent that must run something for a long time (a boot loop, a bulk delete, a soak test) should not keep a
background shell and wake up to check it. `bg` runs the command as a job of its own:

```sh
python delegate.py bg --name "200 boot loops" --lease test-copy --lease build -- python boot_loop.py --n 200 --copy {test-copy}
python delegate.py bg --shell powershell -- "Get-ChildItem big | Remove-Item -Recurse"    # pipes need a shell
```

The command starts detached like any job's runner, so it outlives the agent's session. It takes the slots named with
`--lease` before it starts and holds them until it ends; `{name}` in the command is replaced by that slot's value (or
its number), and `DELEGATE_SLOT_<NAME>` and `DELEGATE_JOB` are set in its environment. `--lease test-copy:2` takes two
slots of one resource; the second is `{test-copy2}` and `DELEGATE_SLOT_TEST_COPY_2`. `--shell` is `none` (the default),
`bash`, `powershell` or `cmd`. All output goes to `output.log` in the job folder, the newest lines show as activity on
the feed, and the job ends as `done` (exit code 0) or `failed`, with the exit code and the last 40 lines of output as
its result. It is on `board`, the feed and mission control, `cancel` stops it, `--max-minutes` (default 600) limits it,
and `wait --any` reports it exactly once. An agent that needs the result runs `wait <job_id>` in the foreground; one
that does not simply ends its turn.

## Screenshots with a record: `capture`

The claim checks can tell that an image exists and has the stated size, not what it is a picture of. `capture` closes
most of that gap:

```sh
python delegate.py capture D:/work/menu.png --process TheApp.exe    # or --window "<title text>", --pid <n>, --foreground
python delegate.py capture --list                                   # the windows it can see
DISPLAY=:73 python3 delegate.py capture /work/menu.png --process TheApp.exe    # a Wine, Proton or Linux program
```

It saves the client area of that program's window and writes `menu.png.capture.json` beside it: window title,
program, real pixel size, whether the window had a border, the monitor's size and whether the window fills it, whether
it was in front, and a hash of the image. It never activates or moves the window: a window that is in front is copied
off the screen, a covered one is asked to draw itself, and if one way gives a flat colour the other is tried
(`--method screen` or `--method window` forces one). A program that ignores Windows display scaling is captured at the
size it actually renders, and the stretched on-screen size is recorded. An evidence entry may then say
`"process": "TheApp.exe"`, `"window": "<title text>"`, `"borderless": true` or `"fullscreen": true`; the result checks
compare those (and the word "borderless" in `shows`) with the record and flag a picture of another program or window, a
window that had a border, a blank capture, and an image that was cropped or edited after capture. A `process` or
`borderless` claim on an image with no record is flagged as uncheckable. Unflagged screenshots are listed in the result
summary as `SCREENSHOT: captured from ...`, and the review page shows the same line under each image. Some programs
draw nothing into a background capture; the helper says so instead of saving a wrong picture as proof.

**Wine, Proton and Linux programs.** Windows' own capture calls return a flat colour when they are made inside Wine, so
there the window is captured through X instead. Run the command where the program runs, with that program's X display
in `DISPLAY` (or `--display :73`): it finds the window with `xwininfo` and `xprop` by title, program or Linux process id,
copies that one window with `xwd -id`, converts it to PNG pixel for pixel (no crop, no scaling) and writes the same
record, with `"method": "xwd"` and the display. It needs `xwininfo`, `xprop` and `xwd` (packages `x11-utils` and
`x11-apps`) and no other package. The command may be run with the machine's own `python3` or with a Windows Python
inside Wine; the latter hands over to `python3`. Under WSL it refuses display `:0`, which is the desktop the machine's
owner is using, and with no display set it prints `NOT CAPTURED` with the reason. A path under `/mnt/<drive>/` is cited
in its Windows spelling, so the result checks on the Windows side find the image and its record, and they treat it like
any other capture. One difference: a Wine program can draw its own title bar inside its X window, so whether such a
window was borderless cannot be read from X; that claim is then reported as unchecked instead of being confirmed or
flagged.

## Writing a file: `save`

For agents whose Write tool is refused: `python delegate.py save <path>` writes whatever is piped into it (parent
folders are created; `--force` replaces an existing file, `--append` adds to it).
`save <path> --from <job_id or agent-id>` writes that finished job's or Claude Code subagent's final message, so a
report that only exists in a final message can be put on disk without any quoting.

## Spend and the digest

```sh
python delegate.py spend -n 5          # recorded Claude API spend, with the last five jobs
python delegate.py digest --hours 12   # what finished while you were away
python delegate.py nous-credit         # whether a 402 from Nous Portal holds paid Nous jobs; --clear after a top-up
```

`board`, the feed and mission control show the Claude API spend recorded this calendar month, against
`claude_api_monthly_usd` if you set one, and the month's Nous spend against `nous_monthly_usd` (and `CREDITS USED UP` once Nous Portal answered 402). Other providers' quotas
are not visible to this tool. Costs and caps per backend are in [BACKENDS](BACKENDS.md).

`digest` sorts what finished into what is waiting for an answer, what needs a look (failed or flagged), what is yours
to do, and what was left open; `--send` also pushes it through your alerts. Schedule it with your operating system's
task scheduler for a morning summary.

## Watching in a terminal

```sh
python delegate.py watch
python delegate.py watch <job_id> --stall 10 --loop 6 --no-color
```

`watch` follows running and newly started jobs; supply job IDs to follow only those jobs. It prints a line when a Claude
Code subagent starts, finishes, goes quiet or seems to loop, and follows subagents only when no job IDs are given.
`--stall` is in minutes and overrides `stall_seconds`; `--loop` overrides `loop_count` ([CONFIG](CONFIG.md)).

## Native Codex references

`board`, `watch`, `digest` and `wait --any` also observe native Codex sessions. IDs are `codex-<full thread UUID>`, distinct from Claude's `agent-<id>`. `reviewed` and `run --after` accept that ID or the full UUID; `codex:<role>#<suffix>` is accepted only when unambiguous. UUID timestamp prefixes are deliberately refused. Copy the full ID from the board when in doubt.

Only active native turns keep `wait --any` waiting. Connection failures are reported once, using `codex-native-seen.json` separately from Claude history; the first scan treats existing failures as history. Ordinary silence becomes lost, not a fabricated connection failure. Native `--after` uses the latest observed turn state: it does not guarantee that the user will never resume that chat. For a stable milestone use a finished relay job. Native dependencies are watched by `wait --any` or the feed watcher. Native sessions cannot receive relay `tell` or `answer` messages or be resumed by this tool.

When invoked from a Codex session, `wait --any` excludes the caller and its discovered ancestors using `CODEX_THREAD_ID` (or `CODEX_SESSION_ID`), preventing the supervisor from waiting on itself. They remain visible in the feed and board.
