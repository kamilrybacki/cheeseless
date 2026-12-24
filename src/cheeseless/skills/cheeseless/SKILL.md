---
name: cheeseless
description: >-
  Has a program or a change written by agents that never see its acceptance tests. Use when the user
  mentions cheeseless, wants something built, changed or fixed against hidden acceptance tests, or
  wants a coding agent that cannot read the tests, bend its code to them or cheat. Also use when such
  a task exists already and the user asks how it is going or what it waits for, or wants it continued,
  approved or stopped. In Polish, for example: "zrób to przez cheeseless", "ukryte testy
  akceptacyjne", "żeby agent nie widział testów", "co z zadaniem w cheeseless?". Not for writing,
  fixing or running a project's ordinary tests.
license: Apache-2.0
---

# cheeseless

One agent turns a spec into hidden acceptance tests. Another writes the program and hears only which
criteria fail. You are the **operator**: you work out the spec with the user, start one stage after
another and hand over a branch.

This is for the agent the user talks to. If your prompt makes you the test writer, the reference or the
coder, do what that prompt says and leave this page alone.

What an operator does is written down in one place: `cheeseless guide` prints it, and every reply ends
with a `Next:` line that says what to do now. This page only gets you there.

## Until you have read the guide

- Do not write the program or its tests, not even as a draft, and do not hand them to sub-agents of
  yours. Only cheeseless starts the agents that do.
- Do not look for the hidden tests. That includes `~/.local/state/cheeseless` and
  `cheeseless log --hidden`.
- `cheeseless approve` is the user's decision, about the tests whose id it names. Do not run it because
  the tests look fine to you.

## Get there

1. **Tools or commands.** An MCP server called cheeseless has tools named `guide`, `status`, `step` and
   so on, which do the same as the commands. Use them if you have them. Codex needs them: its shell runs
   in a sandbox, and cheeseless cannot start boxes of its own in there. `cheeseless-setup` says how to
   connect the server.
2. **`cheeseless status`**, in the project's directory. If the command does not exist, the
   `cheeseless-setup` skill installs it. If a task is under way, read the guide, then go on where the
   reply's `Next:` line says.
3. **`cheeseless doctor`**, if there is no task. Every `FAIL` has its remedy below it, and
   `cheeseless-setup` knows more. A `warn` does not stop you. This one is a command only, and a sandboxed
   shell makes it find faults that the machine does not have: ask the user to run it in a terminal then.
4. **`cheeseless guide`.** Read all of it and follow it from there on.

The first thing it asks for is a contract, and the `cheeseless-contract` skill helps you to write one.
Once there is a branch, `cheeseless-review` takes you and the user through it.

## Does the job fit?

If it does not, say so before anybody writes a contract, and offer to do it the usual way. The user
decides.

It fits when a command can show the result: something goes in, something comes out, and it is clear which
output is right. That covers scripts and programs, parsers, libraries, HTTP services, a bug with an
input that triggers it, and a refactoring after which everything has to work as before.

It does not fit a layout that somebody has to look at, a program that can do nothing without the
internet or an account, or an idea the user still wants to play with. A change that is made faster than
it is described is better made at once.

Tell the user that it takes a while and uses up their quota. In the trial run in cheeseless's README, one
new command for a small script took five turns and 15 minutes.

## Easy to trip over

- `status`, `step` and `wait` end with exit code 3 when you are needed. Your shell tool may call that an
  error. Nothing failed: read the reply.
- A turn goes on without you. In Claude Code, run `cheeseless wait 3600` with `run_in_background` and a
  `timeout` that is longer than the wait. You are told when it ends, and the user can talk to you
  meanwhile.
- The agents get the last commit. Look at `git status` before the first `cheeseless step`, and ask
  whether what is not committed belongs to the task.
- A checkout has one task at a time. For a second one next to it, make a worktree
  (`git worktree add ../NAME`) and write its contract there.
- `.github/`, `acceptance/` and whatever the settings protect are off limits for the coder. If the job
  needs a change there, that part is left for you and the user, after the task.
