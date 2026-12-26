# Agent guidance for Agent Relay Feed

These instructions apply throughout this repository, including automated pull-request reviews.

This is the Python relay/plugin and local task feed for external coding agents. It is tooling, not a game runtime. Read `README.md` and the pages in `docs/` (CLI, SUPERVISING, FEED, BACKENDS, SLOTS, CONFIG, INTERNALS, DEVELOPMENT); the bridge is `delegate.py`, configuration is `delegate_config.py`, the feed is `feed.py` with the pages `feed.html`, `mission.html`, `orbit.html`, `evidence.html` and `queue.html`, and native-session parsing is `claude_agents.py` and `codex_agents.py`, combined by `native_agents.py`. Smaller modules: `mailroom.py` (messages between sessions), `planboard.py` (the plan board: planned work in order, shown on `queue.html`), `leases.py` (slots for shared resources) and `baseline.py` (shared state saved and put back around them), `results.py` (result blocks and claim checks), `retention.py` (which old job folders `prune` deletes or empties), `capture.py` (window screenshots with a record), `notify.py` (alerts), `nous.py` (OpenAI-compatible gateways run by the Kimi CLI, and Nous Portal) with `xkiro.py` (xKiro's free models) and `claude_api.py` (paid backends), `detach.py` (starting runners outside the caller's process tree), `workerjob.py` (a Windows job object holding an unsandboxed worker and everything it starts), `procinfo.py` (the process list and CPU times read straight from Windows), `preguard.py` (the hook that refuses a Nous worker's tool call before it runs), `demo_data.py` (invented feed data). Python 3.10+ and the standard library are the development baseline.

- Keep the distinction between access modes explicit. Codex sandbox flags and tool-disable settings are enforcement; Kimi read/write modes are instructions, not filesystem isolation. Never silently widen access or launch paid/authenticated provider jobs as a test.
- Preserve job identity, resume/backend checks, cancellation, process ownership, timeouts and atomic state/report updates. A running job's wait timeout is not completion. Do not kill unrelated processes or start a duplicate job to poll status.
- Keep the feed read-only and bound to loopback by default. Listening on other addresses is the user's explicit choice (`feed_host` / `--host`). The only writes a page may make are answering a worker's question, sending it a message, the reviewed mark, and moving, grouping, holding, answering, adding, setting the status of, pausing and finishing plan-board cards, and only with the user's `feed_pin`; a page never starts, cancels or changes a job. Keep the PIN check, its lockout and the job-id and card-id validation, and never serve a file by a path taken from the request. `--demo` and the pages' own `?demo` data must not read or change real job data. Treat displayed logs and metadata as untrusted and potentially sensitive; preserve escaping and avoid exposing prompts, file contents, raw tool output or credentials. Do not publish real job history, private paths/IPs/emails or provider credentials.
- Relay reports are unverified worker claims. Keep access/model labels factual; configured model IDs are not proof of current provider availability.
- Plugin `agents/` definitions are generated from `install_agents.py`'s `SPECS` and template via `build_plugin.py`. Edit the source and regenerate together rather than hand-editing checksummed output. Preserve modified/unmanaged user definitions; `--force` must remain explicit. Keep `.claude-plugin/` manifests and `skills/` consistent, and the Antigravity plugin (`.antigravity-plugin/plugin.json`, `antigravity/skills/`) in step with them.
- Ship original code/docs and synthetic demos, preserving `LICENSE` and `NOTICE`; never add game assets, official game logos, decoded game data or secrets.

There is no committed CI workflow. The local validation commands (`docs/DEVELOPMENT.md`), from the root, are:

```
python -m unittest
python build_plugin.py --check
claude plugin validate .claude-plugin/plugin.json
claude plugin validate .claude-plugin/marketplace.json
```

The last two need Claude Code installed; they validate manifests, not provider access or runtime plugin substitution. Use temporary test storage and synthetic jobs. Do not run the user installer, alter client config, open a browser/feed, or call a real agent provider unless the task authorizes that integration check. Report unavailable checks honestly.

Review final diffs and callers for concrete correctness, access-control, data-loss and privacy regressions. Give file/line, trigger and consequence; distinguish hypotheses. Keep work scoped and preserve unrelated edits. Reviews do not authorize committing, pushing, merging, installing, publishing, deployment or sending messages.

Commit messages and pull requests carry no Co-Authored-By, "Generated with" or other attribution lines, and commits keep the owner as author and committer.
