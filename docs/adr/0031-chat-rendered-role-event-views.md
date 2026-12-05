---
status: proposed
date: 2026-12-05
reviewers: []
---
# 0031. Render the test writer and coder as view-only chat sub-threads from a role-event stream

## Context
ADR 0019 shows each role as a view-only pty pane. The operator wants agent work to read like a T3
chat (messages, tool calls, collapsible results) with a gate report beside it. Agents still must
not run as T3 threads (ADR 0019), and the TESTS view shows hidden tests (ADR 0003, 0009).

## Options
- **Parse pty bytes**: rebuild messages from TUI output. Breaks with each TUI version.
- **Agent self-reports through MCP**: incomplete, and relies on the agent obeying.
- **Harness transcript**: read the session record the harness already writes in the sandbox.

## Decision
Harness transcript, normalised per launcher: it is complete and not an agent duty.
- **Adapter** per harness, named by the launcher profile (ADR 0023); no path assumes one vendor.
- **Schema**: closed `role-event-v1` (`message`, `tool_call`, `tool_result`, `status`), each with a
  role, a sequence number and bounded text fields. Nothing else is sent.
- **Transport**: read-only CLI like `dev-events`: `cheeseless role-events --lineage L --role
  {test-writer,coder} [--follow] [--interval N] [--limit N]` prints JSON lines. No new socket, no
  input channel, and no viewer process or fd enters a sandbox.
- **History**: the host keeps a bounded log per role in its state dir (mode 0600) and replays it.
- **No persistence in T3**: the server only forwards the stream to the browser, never to its
  projection or DB. `t3_thread_read` and every MCP or agent-facing tool refuse `cheeseless:` ids.
- **Gate panel**: read-only `cheeseless gate-report --lineage L` prints criterion ids with PASS or
  FAIL from HMAC-verified results (ADR 0004); one that cannot be authenticated prints
  `verdict: UNVERIFIED`, no criteria, exit 0. No failure text, details or stderr (ADR 0005, 0008). T3 shows it as a tab next to the "cheeseless" tab.
- **Bounds**: about 2000 events and 4 MiB per role log, oldest dropped first. One line is at most
  12 KiB: tool input cut at 4000 chars, output at 8000, with `truncated: true`. A non-follow call
  prints at most `--limit` (default 500). The viewer cannot raise them. Local only, no ADR 0007 hop.

## Consequences
- ✅ Roles read as chats, with no pty parsing and no agent cooperation; T3 keeps no copy.
- ⚠️ Unknown transcript records map to an opaque `status` event (kind and size), never dropped.
- ⚠️ Each harness needs an adapter and fixtures; without one the view falls back to ADR 0019.
- ⚠️ The host log holds hidden tests on disk (same-UID reach, ADR 0001); a missed T3 refusal leaks.
