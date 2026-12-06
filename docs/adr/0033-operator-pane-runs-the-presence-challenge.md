---
status: proposed
date: 2026-12-06
reviewers: [openai-codex-cli]
---
# 0033. A host application may own an operator pane that runs the ADR 0017 challenge

## Context
ADR 0017 needs a person on the controlling terminal for freeze approval and the one-time
`--allow-auto` opt-in. In a host application that drives the dev flow, that terminal is a
shell the operator must open by hand. The host wants a pane for it, without giving any agent
a way to satisfy the challenge, to read the code, or to inherit the pane's terminal.

## Options
- **Host types the code**: the host sends the code to the process. Rejected: whoever can call
  the host then passes the challenge, and the code crosses a channel an agent may share.
- **Pane process in a host-owned PTY**: the unchanged challenge runs in a terminal only the
  operator's session can reach. The host stays out of the code path.
- **Agent-facing tool that opens the pane**: rejected, it gives agents a trigger and a view.

## Decision
`cheeseless operator-pane {approve,allow-auto}` does one attended decision and exits. It takes
no subject, actor or waiver on its argv. `approve` freezes the proposal the store and head would
produce (a different baseline fails closed, it never approves another subject), asks for a name
and cannot waive the crosscheck; `allow-auto` records the actor `operator`. It runs only when
stdin and stdout are one terminal that is also its controlling terminal and the foreground job,
and refuses otherwise (exit 2). The code is ADR 0017's, read from `/dev/tty`. The pane creates
no pane, launches no agent and hands its terminal to nobody; the sandboxed verification of
`approve` is detached from it. The host continues only on exit 0 and re-reads the store before
it acts. Only `operator_pane` and `cli/main.py` mention the command; import-linter keeps the MCP
and UDS adapters from reaching it. The host must launch the pane in the operator's repository
and state directory, and keep pane output and input away from every agent-facing path.

## Consequences
- ✅ The operator types the code and a name; nothing else is manual after approval.
- ✅ No argv, stdin, environment or tool call of an agent can answer the challenge.
- ⚠️ ADR 0017's residual stands: an agent that runs the command on a pty it owns, or drives
  the operator's own PTY or screen, passes. The host closes the second case, tested there.
- ⚠️ The pane trusts the host to choose the repository and store and to launch it for the
  operator's session only.
