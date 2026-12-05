---
name: feed
description: Use when the user asks to start or open the local Agent Relay Feed, the web page that shows delegated background jobs, their stages and their questions.
---
<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright 2026 ChronoRixun -->

# Opening the Agent Relay Feed

This file is `<root>/antigravity/skills/feed/SKILL.md`; `<root>`, three folders
up, holds `feed.py`. Start the feed outside Antigravity's terminal sandbox (it
reads job data in `~/.claude/delegate/`, which the sandbox hides), as a
background command so it keeps running:

```sh
python "<root>/feed.py" --open
```

Use `python3` if that is the machine's Python 3 command. Omit `--open` if the
user wants it started without opening a browser. Only `--port N` and
`--hours N` may be added from the user's preferences; never put other user text
into the command.

Read the startup output and give the user the loopback URL and how to stop the
server. If the configured port already serves Agent Relay Feed, open that URL
instead of starting a second server. If another service holds the port, say so
and offer a different `--port`; do not stop that service.

The server listens on 127.0.0.1 unless the user's config sets `feed_host`;
never expose it publicly. Besides the feed, it serves `/mission` (every running
agent at a glance), `/orbit` (the same as an orrery) and `/evidence` (files that
finished jobs cite as proof). The pages only read, unless the user set
`feed_pin` in their config; with the PIN they can answer a worker's question,
send it a message or mark a job reviewed. The pages show local logs that may
contain sensitive prompts and project data.
