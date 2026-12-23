---
status: superseded by ADR-0035 (proposed)
date: 2026-12-04
reviewers: [claude-opus-5-5]
---
# 0026. Give a mid-conversation system text block the tool_result budget

## Context
A dev session was blocked, and the holdout rotated, on one k-gram hit at `message=N role=system
block=text`. Agent harnesses inject mid-conversation `role=system` messages that relay file and
tool output the agent itself produced, the same bytes a `tool_result` carries, as a list of
`text` blocks or a plain string. ADR 0007 gives a user `tool_result` a budget of convergent
k-grams (spec-driven code shares short windows with its hidden tests); the system relay had none.

## Options
- **Keep system text strict**: every relay of correct code can end a session.
- **Make all system and user text tolerant**: user text carries operator prompts, where one
  hidden window is a real leak signal.
- **Add exactly `(system, text)` to the relay set**, both content shapes; all else stays strict.

## Decision
- `RELAYS = {(user, tool_result), (system, text)}`. A relay block is treated like a tool_result:
  a literal sentinel or `TOOL_RESULT_KGRAM_THRESHOLD` distinct hidden k-grams block; fewer only
  warn (content-free, with a count) and land in `tolerated`.
- A string `content` of a system message is a `text` block. `block_spans` maps it under
  `(message, STRING_CONTENT)` to its whole `"content": "..."` member, so raw windows over the
  key, separator and escaped value fall inside the block.
- Still strict: user text, assistant blocks, other system block types, other roles, object keys,
  the top-level `system` field. Duplicate keys or unparseable spans give no tolerance.
- Every decoded leaf outside a relay block (other message fields, non-list `content`, non-object
  messages) is scanned strictly, so a tolerated hash re-sent there blocks.

## Consequences
- ✅ A relay of the agent's own correct code no longer ends a session on a convergent window.
- ⚠️ User text stays strict; operator prompts quoting implementer output can still block.
- ⚠️ Each relay block may carry up to 63 tolerated k-grams, not summed across blocks or
  requests. A per-session aggregate cap is a follow-up.
- ⚠️ Tolerated hashes are exempt from the raw pass body-wide, so one can still pass in a strict
  leaf whose escaped form matches but decoded form does not. ADR 0030 binds exemptions to
  relay span positions. A relay cannot tolerate another block's leak: its span is its own.
