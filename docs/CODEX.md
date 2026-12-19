# Messaging a Claude session from Codex

[Back to the README](../README.md)

A Codex session on the same computer (the desktop app or the CLI) can write to a Claude Code session, including one in
the Claude desktop app, and get its answer. The message goes through the bridge, so neither app has to offer a way in.

## Setting up

Install the skill for Codex from a checkout of this repository, then start a new Codex session:

```sh
python install_agents.py --codex-skill               # writes ~/.codex/skills/message-claude/SKILL.md
python install_agents.py --codex-skill --uninstall
```

`CODEX_HOME` is used when it is set. A skill file you changed is kept unless you add `--force`.

In the Claude session, ask it to wait for messages under a short name. It keeps one background call running:

```sh
python delegate.py wait --any --owner supervisor --listen --wait 43200
```

A session that already waits with `wait --any --owner <name>` for its jobs gets messages to that name too; `--listen`
only keeps it waiting when no job is running. Each call returns when something happens and prints the `NEXT:` command
to start again, so the session goes on listening as long as it follows that.

Then tell Codex, for example, "ask the supervisor session whether the build slot is free".

## What happens

1. Codex runs `message --to supervisor --file <text>`. The command says whether that name is waiting right now.
2. The waiting call in the Claude session returns with `MESSAGE:`, the text, and the `reply` command. In Claude Code a
   background command that ends wakes the session.
3. Claude answers with `reply <message id> "..."`.
4. Codex reads the answer with `mail <message id> --wait 240`.

The commands are described in [CLI](CLI.md#messages-between-sessions). They are not tied to Codex: any program that can
run `delegate.py` on this computer can send a message.

## Limits

- **A session that is not waiting gets nothing until it waits again.** The message stays unread, and `board` shows it.
- **A message is not the owner's word.** Senders name themselves, so a message proves nothing about who wrote it. The
  receiving session is told to treat it as another agent's request that approves nothing. Anything needing the
  owner's approval is still asked of the owner in that session.
- **Codex must run the commands outside its sandbox**, because messages are files in `~/.claude/delegate/mail/`. Codex
  asks for your approval where its settings say so.
- **Only on this computer.** ChatGPT on the web or a phone cannot run local programs. Messages are stored as plain text,
  so keep passwords and keys out of them.
