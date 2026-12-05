# Using Agent Relay Feed from inside Antigravity

[Back to the README](../README.md)

Google Antigravity can drive Agent Relay Feed itself: an Antigravity session hands work to Codex, Kimi, Nous Portal,
Claude API or other Antigravity workers, answers their questions and opens the feed, the same way a Claude Code
session does. (To run Antigravity's models *as* workers, see [BACKENDS](BACKENDS.md#google-antigravity).)

This was tested with the Antigravity CLI (`agy`) 1.5 on Windows. The Antigravity app was not tested.

## Installing

```sh
agy plugin install https://github.com/ChronoRixun/agent-relay-feed
```

or, from a clone, `agy plugin install ./agent-relay-feed`. The plugin is copied to
`~/.gemini/config/plugins/agent-relay-feed/` and adds two skills:

- `delegate`: choosing a worker, writing its brief, starting the job, waiting, answering questions and follow-ups.
- `feed`: starting the local feed and its pages.

Each skill becomes a slash command (`/delegate`, `/feed`), and Antigravity also uses them on its own when you ask it
to hand work off ("give the parser tests to kimi-k3", "have agy-hydrogen review this diff"). You need the backends you
want to use installed and signed in, as for any other use ([BACKENDS](BACKENDS.md)).

The skills come from `antigravity/skills/` (named in `.antigravity-plugin/plugin.json`). The same repository is also a
Claude Code plugin: Antigravity skips its Claude Code skills, whose names the Antigravity skills take, and its
`agents/` relay definitions, which are written for Claude Code's Agent tool. `agy plugin validate` therefore lists
errors for `agents/*.md`; they do not stop the plugin from installing or loading.

## How the skills run the bridge

Antigravity skills have no plugin-root variable, so each skill finds `delegate.py` from its own location (three
folders up from its `SKILL.md`) and runs it by absolute path.

Run the bridge's commands outside Antigravity's terminal sandbox. They keep job data in `~/.claude/delegate/`, which
the sandbox hides, and the workers they start in the background need the network and your own CLI sign-ins, which a
sandboxed command does not have. In Antigravity's default mode you approve each command; in auto mode Antigravity
decides which commands may run outside the sandbox and asks you about the rest. Briefs are written to
`~/.claude/delegate/inbox/`.

A job outlives the command that started it: the session starts it with `--wait 0`, then waits with
`delegate.py wait <job> --wait 240` (or `wait --any` for several jobs), relays any question to you and answers it with
`delegate.py answer`. Everything else (the board, alerts, the feed, slots) works as described in
[SUPERVISING](SUPERVISING.md) and [CLI](CLI.md).

## Updating and uninstalling

The CLI has no update command: uninstall and install again.

```sh
agy plugin uninstall agent-relay-feed
```

Job history in `~/.claude/delegate/` is kept; delete it yourself if you want it gone.
