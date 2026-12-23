---
status: superseded by ADR-0035 (proposed)
date: 2026-12-05
reviewers: [claude-opus-5-5]
---
# 0030. Bind raw-pass tolerance to the relay bytes it was counted in

## Context
The decoded pass counts each relay block's own raw bytes under its budget (ADR 0026, ADR 0027)
and returns the tolerated hashes. The raw-byte pass then treated those hashes as echoes in the
whole body. Escaped bytes (a real newline is `\n` on the wire) are invisible to the decoded
pass outside the relay, so the same window in `system` or an assistant turn passed unseen.

## Options
- **Keep the body-wide exemption**: a relay opens a hole in every other field.
- **Exempt a tolerated hash only in a window wholly inside a relay range**: exact, cheap.
- **Drop raw-pass tolerance**: blocks honest program output that matches escaped test source.

## Decision
- `RequestScan.ranges` holds the absolute `[start, end)` body ranges each tolerated block was
  counted in: the whole block object for a tool_result; for a reminder, the raw bytes of each
  tagged `<system-reminder>` piece, tags included.
- A reminder piece is mapped by walking the block's own `text` string token character by
  character (`json_string.char_offsets`), never by searching the body: any escape form
  (`\n`, `\u000a`, `\/`, UTF-8) maps exactly, and a copy in a sibling key is never the range.
- `DlpScanner.with_relay(echo, tolerated, ranges)` exempts a tolerated k-gram only when its
  24-byte window lies wholly inside one range (bisect over sorted starts with a running max
  end); a window elsewhere, or straddling an edge, blocks with location `raw`.
- A body that looks like an archive gets no relay tolerance at all.

## Consequences
- ✅ A tolerated hash can no longer travel in another field of the same request.
- ⚠️ Fails closed: a block with no span, or a reminder token that does not decode to the
  scanned text, gets no raw tolerance, so honest output there may block.
