---
status: proposed
date: 2026-12-05
reviewers: []
---
# 0031. Render the test writer and coder as view-only chat sub-threads from a role-event stream

## Context
ADR 0019 shows each role as a view-only pty pane. The operator wants agent work to read like a
normal T3 Code chat (messages, tool calls, collapsible results), not a terminal, and wants a
gate report beside it. Agents still must not run as T3 threads (ADR 0019), and the TESTS view
shows hidden tests (ADR 0003, 0009). This extends ADR 0019; it supersedes none.

## Options
- **Parse pty bytes**: rebuild messages from the TUI output. Breaks with each TUI version.
- **Agent self-reports through MCP**: the agent emits its own events. Incomplete, and relies on
  the agent obeying.
- **Harness transcript**: read the session record the harness already writes in the sandbox.

## Decision
Harness transcript, normalised per launcher, because it is complete and not an agent duty.
- **Adapter.** One adapter per harness, chosen by the launcher profile (`launchers.toml`, ADR 0023).
  No code path assumes one vendor. Examples: a Claude Code session jsonl, a Codex rollout.
- **Schema.** The adapter emits a closed `role-event-v1`: `message`, `tool_call`, `tool_result`,
  `status`. Each event has a role, a sequence number and bounded text fields. Nothing else is sent.
- **Transport.** A read-only CLI subprocess, the same way T3 already uses `dev-events`:
  `cheeseless role-events --lineage L --role {test-writer,coder} [--follow] [--interval N]
  [--limit N]` prints `role-event-v1` JSON lines on stdout. No new socket is added. The command has
  no input channel: the viewer cannot write to the agent. No viewer process or fd enters a sandbox.
- **History.** The host keeps a bounded event log per role in its state dir, with the same
  permissions as the other state, and replays it when a view attaches.
- **No persistence in T3.** The T3 server only forwards the stream to the browser. It never writes
  it to its projection or DB. `t3_thread_read` and every MCP or agent-facing tool refuse thread ids
  with the `cheeseless:` prefix. Hidden content never reaches the orchestrator or the coder. This
  covers the TESTS view because of hidden tests; the DEV view uses the same path.
- **Gate panel.** A read-only CLI `cheeseless gate-report --lineage L` prints criterion ids with
  PASS or FAIL, from HMAC-verified results (ADR 0004). An unverified result is shown as
  unverified. It prints no failure text, details or stderr (ADR 0005, 0008). The T3 fork shows it
  as a tab next to the existing "cheeseless" right-panel tab.
- **Bounds.** Log: at most about 2000 events and 4 MiB per role, oldest dropped first, file mode
  0600. One event line is at most 12 KiB: a tool input is cut at 4000 characters and a tool output
  at 8000, with `truncated: true`. A non-follow call prints at most `--limit` (default 500)
  events. The viewer cannot raise these bounds.
- **Egress.** The stream is local. The DLP egress proxy (ADR 0007) is not involved.
- **Agents.** Agents stay host-owned in their sandboxes. No role runs as a T3 thread (ADR 0019).

## Consequences
- ✅ The roles read as chats, with no pty parsing and no agent cooperation.
- ✅ Hidden tests stay on the operator's screen only; the T3 side keeps no copy.
- ⚠️ Transcript formats change between harness versions. A record the adapter does not know maps
  to an opaque `status` event (kind and size only). It is never dropped silently.
- ⚠️ Each new harness needs its own adapter and fixtures. The launcher profile must name one;
  without it the view falls back to the ADR 0019 pane.
- ⚠️ The host log holds hidden tests on disk, as the sandbox transcript does. Same-UID agents
  still reach the store (ADR 0001); permissions, not secrecy, are the control.
- ⚠️ The T3 fork refusal is new code to secure; a missed tool would leak hidden text.
