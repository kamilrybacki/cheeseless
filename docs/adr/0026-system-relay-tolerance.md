---
status: accepted
date: 2026-12-04
reviewers: [claude-opus-5-5]
---
# 0026. Give a mid-conversation system text block the tool_result budget

## Context
A dev session was blocked, and the holdout rotated, on one k-gram hit at
`message=N role=system block=text`. Agent harnesses inject `role=system` messages in the middle
of a conversation to relay file contents and tool output the agent itself produced: the same
bytes a `tool_result` carries. ADR 0007 (and the `tool_result` threshold) gives a user
`tool_result` a budget of convergent k-grams, because code written to a spec shares short
windows with its hidden tests. The system relay got no budget, so one convergent window
blocked the session. Harnesses send the relay either as a list of `text` blocks or as a plain
string `content`.

## Options
- **Keep system text strict**: every such relay of correct code can end a session.
- **Make all system and user text tolerant**: user text carries operator and human prompts,
  where a single hidden window is a real leak signal.
- **Add exactly `(system, text)` to the relay set**, for both content shapes, and keep every
  other block strict.

## Decision
- `RELAYS = {(user, tool_result), (system, text)}`. A relay block gets the same treatment as a
  tool_result: a literal sentinel blocks, `TOOL_RESULT_KGRAM_THRESHOLD` distinct hidden k-grams
  block, fewer only warn (content-free, with a count) and land in `tolerated`.
- A plain string `content` of a system message counts as a `text` block. `block_spans` maps it
  under `(message, STRING_CONTENT)` to its whole `"content": "..."` member, so raw windows over
  the key, separator and escaped value fall inside the block, as they do for a list block.
- Still strict: user text, assistant blocks, every other system block type (`tool_use`,
  `tool_result`, `thinking`, `document`, untyped), any other role, object keys and the
  top-level `system` field. A body with duplicate keys, or one whose spans cannot be parsed,
  gets no tolerance (fails closed).

## Consequences
- ✅ A relay of the agent's own correct code no longer ends a session on a convergent window.
- ⚠️ User text stays strict. Operator prompts that quote implementer output can still block,
  and it is the most likely next block location.
- ⚠️ Aggregate exposure rises: each relay block may carry up to 63 tolerated k-grams, and the
  per-block budget is not summed across blocks or requests. An aggregate cap per session is a
  follow-up.
- Tolerated hashes are exempt from the raw pass across the whole body, not only inside the
  relay span. So every decoded string leaf outside a relay block is now scanned strictly:
  every message field other than `content` (`name`, `role`, `tool_calls`, ...), non-list
  `content`, and any message that is not an object. A tolerated hash re-sent in such a field
  blocks.
- ⚠️ Residual: a tolerated hash can still pass in a strict leaf whose *escaped* raw form
  matches while its decoded form does not (the escaped-output case of the raw pass). Binding
  raw exemptions to the relay span positions is a follow-up.
- A relay cannot tolerate a leak in another block: its raw span holds only its own bytes, and
  windows straddling the span edge stay strict.
