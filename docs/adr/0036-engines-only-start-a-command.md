---
status: proposed
date: 2026-12-23
reviewers: []
---
# 0036. Let an engine only start a command line; keep box, prompt and result out of it

## Context
Operators run agents in different places: in the background, in Herdr or tmux panes, through their own
orchestrator. ADR 0014 and 0019 built one such place into cheeseless, and terminal handling became
part of the security boundary.

## Options
- **Support one orchestrator well**: excludes everyone else and ties releases to its CLI.
- **A rich backend interface** (start, prompt, wait, read, state): each adapter re-implements turns, and
  "is it finished" depends on how well a tool guesses from screen content.
- **A thin one**: the engine starts one command line somewhere and returns.

## Decision
The thin one. cheeseless prepares a turn directory and one self-contained command line,
`cheeseless turn DIR`. That process builds the box, feeds the prompt, prints a readable transcript
and writes the result. Whether it runs is known from a lock file it holds, whether it finished from
the result file, so neither depends on the engine.
- Built in: `process`, `herdr`, `tmux`, `command` (a template for any launcher) and `manual` (the
  operator's own orchestrator starts the command). Others register as an entry point.
- An engine may show status and call for attention where its tool can; both are best effort.
- Drivers are a separate axis: they know an agent's CLI (`claude`, `codex`, or any command).

## Consequences
- ✅ An adapter is about one function, and none can weaken isolation or misreport a result.
- ✅ The same task can move between engines from one turn to the next.
- ⚠️ Turns are headless everywhere: a pane shows the transcript, not the agent's own TUI.
- ⚠️ An engine must share the file system with the host; running turns on another machine needs more.
