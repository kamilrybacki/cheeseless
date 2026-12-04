---
status: accepted
date: 2026-12-05
reviewers: [claude-opus-5-5]
---
# 0027. Give the inside of a user text's system-reminder span the tool_result budget

## Context
A dev session was blocked on one k-gram hit at `message=N role=user block=text`. Agent harnesses
(Claude Code) inject `<system-reminder>...</system-reminder>` spans inside user text blocks and
user string content. They relay the agent's own file and tool output, the same bytes a
`tool_result` carries. ADR 0026 gave `(system, text)` that budget but left user text strict.

## Options
- **Keep user text strict**: a relayed span of correct code can end a session.
- **Make all user text tolerant**: operator prompts live there; one hidden window is a real leak.
- **Tolerate only the inside of well-formed reminder pairs**; everything else in the block stays strict.

## Decision
- In a user `text` block (list shape) or user string content, the substrings between an exact
  `<system-reminder>` and `</system-reminder>` get relay treatment via `_scan_relay` with
  `TOOL_RESULT_KGRAM_THRESHOLD`, counted per block across all its reminder spans.
- Pairs must be well formed and non-nested. An unterminated opening tag, a stray closing tag, a
  pair containing another opening tag, or a near-miss tag gives no span and stays strict.
- Text outside the spans, the tags, and every other leaf of the block is scanned strictly: one
  k-gram blocks. The relay count runs over each reminder with its tags, so a window straddling a
  tag edge (whole in neither the outside pieces nor the bare inner text) is still counted. Literals always block, inside or outside.
- Raw-byte tolerance is span-bound. The JSON-escaped form of each reminder (ASCII-escaped or
  UTF-8) is searched in the block's own raw slice from `block_spans`; only a unique match is passed
  as `own`. No match, several, or ambiguous encodings pass no raw bytes (fails closed).
- Duplicate keys in the body give no tolerance (ADR 0026 rule).

## Consequences
- ✅ A harness reminder relaying the agent's own correct code no longer ends a session.
- ⚠️ Anyone who can put text in a user block can wrap it in tags to get the budget: up to 63
  tolerated k-grams per block. The budget is per block and is not summed, so N reminder-bearing
  blocks (or requests) may carry up to 63×N distinct tolerated k-grams in total; a request-wide
  or per-session aggregate cap is a follow-up.
- ⚠️ A body that escapes the reminder differently (e.g. `\u003c`, `\/`) has no raw tolerance, so
  an escaped-source window can still block there.
- ⚠️ Tolerated hashes stay exempt from the raw pass body-wide, as in ADR 0026.
