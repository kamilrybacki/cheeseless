---
status: proposed
date: 2026-12-23
reviewers: []
---
# 0034. Run each agent turn as a process and let the host compute the next step from facts

## Context
Agents held the controls: they called MCP tools to end a phase, to run the gate and to dispute.
That needed a verifier socket with peer checks, session generations, six stores, TUI panes and an
attempt state machine; 29 of the 61 commits from 2 to 5 December were fixes. Agents could not talk to
each other, and a broken host reached the coder as failed criteria.

## Options
- **Keep repairing the parts**: each fix so far added a state, a tolerance or a timeout.
- **One long session per role, host injects messages**: keeps the TUI and its dialogs.
- **A turn is a process; the host owns everything between turns.**

## Decision
A turn is a process. It gets its mail on stdin, works in a box, leaves files and exits.
- **Facts, not phases.** One append-only journal per task. Each fact names the digests it was
  computed from; the next step is the first fact that is missing or stale. There are no
  transitions, so none can be invalid, and a crash costs one step.
- **Mail is the only channel.** One inbox per role; the host writes verdicts, questions, answers
  and problems into it. A question is answered before anything is judged.
- **Limits, not locks.** Every loop is bounded by a turn count and ends in a pause for the operator.
- **A machine failure is its own outcome.** It is never a verdict and never reaches a coder.
- **The operator** is whoever drives: an agent the user talks to, or the user. It gets the same tools
  as CLI and MCP, sees public facts by default and approves the lock.

Supersedes 0004, 0008, 0013 to 0017, 0021 to 0025, 0028, 0031, 0032 and the dispute channel of 0009.
The roles of 0009, the box of 0003 and the broker of 0010 stay; every test run now uses that broker.

## Consequences
- ✅ No sockets, sessions, panes or tool timeouts between an agent and the host.
- ✅ A wrong test or an unclear spec is settled by the test writer, with full output, in minutes.
- ⚠️ A person can no longer type into a running coder; they send it mail instead.
- ⚠️ The typed terminal challenge (0017) is gone: an operator agent can approve. The journal records
  who did, and the guide tells it to ask first.
- ⚠️ State of version 0.0 cannot be carried over; contracts and hidden tests can, unchanged.
