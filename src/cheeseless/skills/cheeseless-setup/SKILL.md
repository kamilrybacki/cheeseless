---
name: cheeseless-setup
description: >-
  Installs cheeseless and gets a machine ready for it. Use when the cheeseless command is missing, when
  `cheeseless doctor` finds something, when a task has stopped because of a login, a quota, a model name,
  bubblewrap or a tool that is missing in the boxes, or when the user wants to choose who plays which
  role, watch the agents in Herdr or tmux, connect the MCP server, or update or remove cheeseless and its
  skills. In Polish, for example: "zainstaluj cheeseless", "ustaw cheeseless pod Herdra", "cheeseless
  doctor pokazuje FAIL". Not for questions about a task that runs as it should.
license: Apache-2.0
compatibility: Linux with bubblewrap, git, Python 3.12 or newer, and the claude or codex CLI
---

# Set up cheeseless

It needs Linux, Python 3.12 or newer, git, [bubblewrap](https://github.com/containers/bubblewrap) and
`claude` or `codex`. There is no version for macOS or Windows: there it takes a Linux machine, real or
virtual, that has the project on it.

You run the commands and edit the settings. The user does everything with `sudo`, and the logins. Never ask
for a token in the chat, and do not open the files that hold one.

## Install

1. `uv tool install git+https://github.com/kamilrybacki/cheeseless`. If the shell cannot find
   `cheeseless` after that, `uv tool update-shell` repairs the PATH for new shells.
2. `cheeseless init` writes `~/.config/cheeseless/config.toml` and never overwrites one. Inside a repository
   it also puts an empty contract into `acceptance/contract`.
3. The agents use the login that `claude` or `codex` has on this machine. If one of them works in the user's
   terminal, there is nothing to do. If not, the user starts it once and logs in.
4. `cheeseless doctor`, in the project if there is one. Do what it says and run it again, until its last line
   is `Ready.` Whether a login is still accepted shows only when an agent takes its first turn.

## What the user should decide

Propose something for each and ask once:

- **Who plays which role**, under `[roles]`. A reference with another model than the test writer's finds more
  sentences that can be misread. With both CLIs installed, `cheeseless init` has set it up like that.
- **Where the agents run**, as `engine`. `process` works in the background, `herdr` and `tmux` show each role
  in a pane or window of its own. Herdr has to be running already. This can be changed in the middle of a task.
- **How much they may use up**, under `[limits]`: turns for each role, minutes for each turn.

All settings: https://raw.githubusercontent.com/kamilrybacki/cheeseless/main/docs/reference.md. Engines:
https://raw.githubusercontent.com/kamilrybacki/cheeseless/main/docs/engines.md.

## Commands or MCP

An agent whose shell is not sandboxed needs only the command. An agent without a shell needs the MCP server,
and so does Codex: it runs shell commands in a sandbox where cheeseless cannot start its boxes, while MCP
servers run outside of it.

```sh
codex mcp add cheeseless -- cheeseless mcp
claude mcp add --scope user cheeseless -- cheeseless mcp
```

The tools are there in the next session. If the client does not find the command, give it the full path that
`command -v cheeseless` prints. A server that is started inside a repository serves that one; started
anywhere else, each tool takes a `repo`.

If these skills came as a plugin, so did the server. When Claude Code was started before the command was
installed, that server has failed, and Claude Code tries it again only after 15 minutes. The user can type
`/mcp reconnect all` instead of waiting. The commands work in the meantime.

## When something is wrong

| It says | Then |
| --- | --- |
| `FAIL boxes`, with "Permission denied" on Ubuntu | the lines below it add an AppArmor profile. They need `sudo`, so the user runs them. |
| `FAIL boxes`, with "Operation not permitted" | your own shell is sandboxed. Use the MCP tools, or have `cheeseless` run outside the sandbox. The machine may be fine. |
| `no login`, although a key is set | it is set in another shell. An MCP server sees only what its client passes on. The login of the CLI itself always works. |
| `the login ... has ended` | the user starts that CLI in a terminal and logs in again. |
| `command not found in a box`, or a build that cannot reach a host | boxes see `/usr` and the project, and nothing of the home directory. [references/toolchains.md](references/toolchains.md) has tried settings for uv, Node, Rust and Go. |
| an agent failed three times | the reply gives the reason, and `cheeseless log --turn N` shows more. An expired login: the user logs in again with that CLI. A used-up quota: `cheeseless assign ROLE AGENT` gives the role to another agent. |

Then `cheeseless step` goes on where the task was. Nothing is lost.

## Update and remove

```sh
uv tool upgrade cheeseless
cheeseless skills install       # brings the copies of these skills up to date
```

```sh
cheeseless skills remove
uv tool uninstall cheeseless
```

What stays is the user's: the settings in `~/.config/cheeseless`, and all tasks with their hidden tests in
`~/.local/state/cheeseless`. Ask before you delete either.
