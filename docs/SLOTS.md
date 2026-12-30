# Slots for shared resources

[Back to the README](../README.md)

On a machine that several agents and its owner share, the `resources` config key names what must not be used at the
same time:

```json
"resources": {
  "build":     {"slots": 1, "rule": "any compiler or full test-suite run"},
  "test-copy": {"slots": 2, "values": ["/work/copy-1", "/work/copy-2"],
                "yield_to": ["TheApp.exe"], "rule": "launching the application under test",
                "baseline": {"registry": ["HKCU\\Software\\Vendor\\TheApp"],
                             "files": ["%LOCALAPPDATA%/TheApp/last-session.txt"]}}
}
```

| Field | Meaning |
|---|---|
| `slots` | How many holders at once (1 to 64) |
| `values` | Optional, one per slot: what a holder is handed, such as its own folder |
| `yield_to` | Optional program names of the machine's owner; see [Giving way to the owner](#giving-way-to-the-owner) |
| `rule` | What a worker needs the slot for, in the words its prompt will show |
| `baseline` | Optional state all holders share; see [Shared state](#shared-state-baseline) |
| `quiet` | Optional `true`: a [quiet window](#quiet-windows) takes this resource unless it names others |
| `watch` | Optional program names that should only run under this resource's slot; see [Programs running without a slot](#programs-running-without-a-slot) |
| `min_free_gib`, `default_gib` | Optional RAM floor and the estimate of a lease that names none; see [Memory floors](#memory-floors) |
| `min_free_vram_gib`, `default_vram_gib` | The same for graphics memory (NVIDIA cards, read with `nvidia-smi`) |
| `warmup_minutes` | How long a new holder's estimate counts before its memory shows in the measurement (default 5) |
| `drain_after_minutes` | Optional: after this long, new leases give way to the oldest waiter; see [Draining for a long waiter](#draining-for-a-long-waiter) |
| `remote` | Optional name of the machine the resource is on, such as `"the build PC"`; see [Slots on another machine](#slots-on-another-machine) |

## Leasing

Every job's prompt then lists these with their rules and tells the worker to run `delegate.py lease --job <id> <name>`
before such work and `release` afterwards. `lease` waits for a free slot and prints `GRANTED` (with the slot's value,
such as the folder to use) or `NOT YET` with the reason. Slots a job still holds are freed when it ends, and a holder
that died loses its slots. Anything outside a relay job, such as a Claude Code subagent, takes part with
`lease --as <name> <resource>`; those slots expire after three hours unless leased again (or `--hours N`, up to 24). A task that needs several
slots of one resource at once (a host and a guest copy) asks with `lease --count 2`: it gets all of them or none.
`--card <id>` names the plan card the work is for, which then shows that it runs ([CLI](CLI.md#the-plan-board-plan)).
A holder told `NOT YET` waits in a queue: asking again keeps its place, and the place lapses 15 minutes after its last
ask. To let others go first, `release --as <name> <resource>` takes the place back (`WITHDRAWN: ...`), and
`lease ... --to-back` gives it up and asks again at the end of the queue; both work for a quiet-window request too
(`release quiet` takes back one not yet granted). A
`bg` job takes its slots with `--lease <name>` or `--lease <name>:2` ([CLI](CLI.md#long-commands-bg)).

```sh
python delegate.py slots          # who holds what, for how long, and who is waiting; also on `board` and the pages
python delegate.py release --job <job_id> build     # take a slot back by hand
```

`slots` and `board` show how long each holder has had its slot, the stage a job holder last named, and who was
refused and is still asking (`build 1/1: job-a (35m, running tests) | 2 WAITING: job-b (12m), reviewer (3m)`), so a
long holder, and what it is doing with the slot, is easy to spot.

A script that needs to know who holds what reads `python delegate.py slots --json`: each resource lists its holders
(`held`) and the holders waiting for it (`waiting`) apart, with times and stages, plus the quiet windows and warnings.
Do not parse the text of `slots`, where holders and waiters share one line.

From a script, `lease` waits up to `--wait` seconds. It exits 0 only when it prints `GRANTED`, and 3 for every other
answer: `NOT YET`, a wait that would be too long, or `NOT GRANTED` (a missing holder name, a bad quiet-window request).
So `lease ... && <work>` stops without the slot. To run one step after another without polling for processes:

```sh
until python delegate.py lease --as nightly game --wait 600; do sleep 5; done
./run-the-measurement.sh
python delegate.py release --as nightly game
```

- `NOT GRANTED` is a mistake in the command, so asking again gets the same answer: read what it prints the first time.
- A pipe hides the exit code: in `lease ... | tail -1 && <work>` the shell sees `tail`'s. Use `set -o pipefail`, or
  check the text.
- To check the text, look for a line that **starts** with `GRANTED`; `NOT GRANTED` contains the word too.
- A caller that treats every non-zero exit as an error (`set -e`, Python's `check=True` and `check_output`) has to allow
  3 if it means to ask again.

A session that takes some but not all slots of a resource a quiet window covers is told that others can still use
it (`NOTE: you hold 1 of 2 build slots ...`): holding one build slot does not keep builds off the machine. For a
measurement, take a quiet window.

Inside a job, `lease` and `release` always act for that job (its runner sets `DELEGATE_JOB`), even when given
`--as <name>`, so a worker finds a slot its runner already took for it instead of queueing behind itself.

Keep a slot only for the work it guards. A resource for compiling and a separate one for long test runs let one job
compile while another tests; release the compile slot as soon as the compile ends.

## Memory floors

Slots count programs, not memory: four game slots let four games start at once even when the machine has RAM for
two. A resource with a floor also checks memory before it grants a slot:

```json
"game": {"slots": 4, "min_free_gib": 16, "default_gib": 6, "min_free_vram_gib": 5, "default_vram_gib": 4}
```

```sh
python delegate.py lease --as game-a game --gib 8 --vram-gib 5     # what this work will use
python delegate.py lease --as light-a game --gib 6 --floor 8          # a project that needs a lower RAM floor
```

The floor is the free memory a launch needs before it starts ("16 GiB free before launch"). A slot is granted only
while free memory now, less the estimates of holders granted in the last `warmup_minutes` (their program may not have
loaded yet), is at or above the floor. Otherwise the answer is `NOT YET: free RAM is 10.0 GiB once the programs still
loading take theirs (18.0 GiB free now; still loading: game-a 8 GiB, 1m30s ago), below the 16 GiB a launch needs for
game`, and the request waits like any other. A request's own estimate is not taken off its own floor: it is kept with
the slot and held back from the requests that follow while the program loads, so two launches never count on the same
free memory. `--gib` and `--vram-gib` default to the resource's `default_gib` and `default_vram_gib`; `--floor`
replaces the RAM floor for that request.
Free memory is measured live, so the owner's own programs count too. `slots`, `board` and `slots --json` show each
holder's estimate and the free memory against the floors. Estimates are declared, not enforced: a program that uses
more is only seen by the next request's measurement, and nothing running is stopped. Memory that cannot be read
blocks nothing. A `bg --lease` uses the resource's defaults.

## Draining for a long waiter

A request for several slots (`lease ... game --count 4`) fits only when all of them are free, so a stream of
single-slot leases can keep it waiting for good. With `drain_after_minutes` set on the resource
(`"game": {..., "drain_after_minutes": 20}`), once the oldest waiter has waited longer than that, new leases of that
resource by anyone else wait (`NOT YET: draining game for big-run (waiting 25m, needs 4 slots): new leases wait until
it has its turn`) until it is granted. Holders keep their slots and may renew them; nothing running is stopped.
`slots` and `board` show `DRAINING for big-run` on the resource's line, and `slots --json` has `draining`.

It drains only for a waiter that could be granted once the current holders leave: enough slots, and its memory floors
met by the free memory now plus the estimates the holders declared. One that could not fit even then (the owner's
own programs use the memory) holds nothing back, and the board says why it waits: `big-run waits for 16 GiB RAM free
before launch (9.0 GiB now, 11.0 if all holders left), so nothing is held back for it`. Waiters are taken oldest first.
A waiter that stops asking lapses after 15 minutes, as always, and the drain ends with it.

## Quiet windows

Some work needs the machine to itself, such as a timing run that nothing else may slow down. A quiet window reserves
every slot of several resources at once, for a fixed time:

```sh
python delegate.py lease --as timing quiet --max-minutes 45            # the resources marked "quiet": true
python delegate.py lease --job <job_id> quiet --max-minutes 45 --kinds build,game
python delegate.py release --as timing quiet
```

Mark the resources it takes by default with `"quiet": true` in their config (`"build": {"slots": 2, "quiet": true}`);
`--kinds` names others. `--max-minutes` is required (1 to 480).

- It takes nothing until every slot of every one of those resources is free, then takes them all in one step, so it
  never holds some while waiting for the rest.
- While it waits it is queued: other holders get no new slots of those resources (`NOT YET: a quiet window for timing
  is queued ...`), so a stream of short leases cannot starve it. Slots already held run out normally. A holder that
  already has a slot of one of those resources may still take more; otherwise it would wait for the window while the
  window waits for it.
- Its place lasts while the holder keeps asking: run the same `lease` command again when it prints `NOT YET`. A
  request nobody has repeated for 15 minutes lapses, and a job's request ends with the job. Several quiet windows
  that share a resource are granted in the order they were asked for.
- It ends by itself after `--max-minutes`, and every slot that came with it goes back then (including slots of those
  resources the holder had before). A job holder is told a few minutes before. `release quiet` ends it sooner.
- `slots`, `board` and the pages show it: `QUIET: queued for timing (build, game, 45 min) since 3m ago; waiting on
  build: job-a, compiling the engine` names the holders to ask, and `QUIET: held by timing (build, game), 31 min left`.
  Waiting lists of those resources say they are behind the window.
- Background commands (`bg`) take no slot unless they ask with `--lease`, so a quiet window does not stop them; `bg`
  prints the window when one is held or queued.
- A script run as part of the window leases as the window's holder (`--as timing`): that holder already has every
  slot, so the lease is granted at once, and releasing one resource gives back only what it leased itself, never the
  slots that came with the window. Leasing under another name waits like everyone else; the reply names the holder to
  use instead.
- A worker whose lease is held back by it for longer than `lease_long_wait_minutes` (20 by default) is answered at
  once instead of waiting: `NOT YET: ... That is about 85 minutes, too long to wait. Do not ask for build again in
  this job: finish everything that does not need it, then end your report with this step listed as NOT RUN ...`.
  Otherwise a worker keeps asking, and paying for each turn, for as long as the window lasts. Named holders such as
  scripts wait as before. `0` turns it off.
- While it is held, new Codex jobs wait in the queue and start when it ends, given back or run out, even with
  nobody around (the queue watcher, [CLI](CLI.md)); `run --ignore-quiet` starts one anyway, and the holder's own
  jobs are not held back. `board` lists them as `behind the quiet window of <holder>`.

## Programs running without a slot

`slots` and `board` warn when a program that belongs to a resource runs while nobody holds that resource:

```
  WARN: compilers running while nobody holds build: cc1plus x5
  WARN: programs running while nobody holds game: probe-tool x1
```

A resource's `watch` lists its programs (`"game": {"slots": 4, "watch": ["probe-tool", "local-server"]}`; the
`.exe` suffix and letter case do not matter). A generic name can be narrowed by a folder: `"runtime/app.exe"` matches
only an `app.exe` whose path has a `runtime` folder in it. A resource named `build` also watches `compiler_processes`
([CONFIG](CONFIG.md)), but a compiler counts only while it is working: the board samples its CPU time for about a
second and a half, so idle helper processes that a build tool keeps around for the next build (MSBuild's reusable
nodes, for example) do not trip it. Programs in `watch` count whether or not they are busy. A sample another `slots`
or `board` call took in the last two minutes stands in for that wait, so a board polled every minute does not pause.

A program that only shows up as its interpreter can be matched by its command line: an entry with a space,
`"python server.py"`, matches a `python` whose command line has `server.py` as a whole argument or at the end of a path
(`python D:\srv\server.py`, not `oldserver.py`). The warning names it by the entry (`python server.py x1`). Command lines
are read only for the programs such entries name.

This catches work that skipped the lease, or a worker left running after its job; it cannot tell which job started a
program, only that no slot of that resource is held.

## Giving way to the owner

While a program listed in `yield_to` is running and is not an agent's own (as the feed's process watcher judges it),
nobody new is granted that resource, and `slots` says so. While a worker holds a slot on such a resource and the owner
starts one of those programs, the runner tells the worker once to stop using it and release it. Like every message, it
lands at the worker's next stage change. A slot that is already held is not taken away.

## Shared state (`baseline`)

Some programs keep settings in one place for the whole machine, such as a registry key or a file in the user's
profile, so every copy under test reads and writes the same ones. A holder that saves those settings, runs, restores
them and compares can then be broken by any other holder, and the only cure is to run one at a time. A resource's
`baseline` moves that job to the slots instead:

1. The named registry keys (Windows; at least two levels below `HKCU` or `HKLM`) and files are saved when the first
   holder is granted a slot.
2. Later holders simply join. Holders run side by side and never save, restore or compare that state themselves; their
   prompt says so.
3. Once the last holder has gone (released, ended, or died) the state is put back, read again and compared. Only what
   differs is written.

`slots` shows `shared state saved 35m ago` while it is held and `shared state put back 2m ago (1 change undone)`
afterwards; a restore that fails is retried at every later check and shown as `NOT RESTORED`. The saved copy is
`baselines/<resource>.json` in the delegate folder and the outcome of the last restore `baselines/<resource>.last.json`.

Limits:

- If nobody runs `slots`, `board`, `wait --any`, a release or the feed after the last holder died, the restore waits
  until someone does.
- Holders that were already running when `baseline` was configured keep their slots, and nobody new is granted one
  until they have finished, so that a half-changed state is never saved. If one of them keeps its slot for a long time
  without using the resource, release that slot by hand once you are sure nothing is running.
- Whatever the owner's own program writes to that state while agents hold slots is put back too.

## Slots on another machine

A resource can stand for another computer, such as a second PC for builds or a laptop for short test runs. A session
on this machine holds its slot for the work done there, so nothing has to run on the other machine; the bridge has no
way to see or stop what happens there either, so the slot is an agreement between sessions.

```json
"second-pc": {"slots": 1, "remote": "the build PC", "rule": "a build or a test run on the build PC"}
```

- **Held by name.** A session takes the slot with `lease --as <name> second-pc` for the work done there, and gives it
  back with `release`. Jobs on this machine cannot lease it, and the instructions they get do not list it.
- **Longer holds.** A named holder's slot lasts 3 hours unless it is leased again. For longer work, ask for more:
  `lease --as <name> second-pc --hours 8` (up to 24). Asking again, with or without `--hours`, renews it. `slots` and
  the feed show when each named hold ends (`until 18:00`).
- **Labelled.** `slots`, `board` and the feed show the resource as `second-pc (on the build PC)`, and `slots --json` gives
  `remote`.
- **Settings that act on this machine are dropped**, with a warning when the config is read: `quiet`, `yield_to`,
  `watch`, `baseline` and the memory floors. A quiet window here does not cover the other machine, and that machine's
  free memory and running programs cannot be seen from here.

## What slots cannot do

This is cooperative: it tells workers when they may go ahead and gives each its own slot, but it cannot stop a worker
that ignores its instructions.
