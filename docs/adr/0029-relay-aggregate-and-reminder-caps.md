---
status: superseded by ADR-0035 (proposed)
date: 2026-12-05
reviewers: [claude-opus-5-5]
---
# 0029. Cap new relay k-grams per request and reminder pairs per block

## Context
ADR 0026 and ADR 0027 give each relay block up to 63 tolerated k-grams, not summed, so a leak
split across several relay blocks of one request passes. Tolerated hashes are not echoes: the
history is re-sent on every request, so the tolerated union of a request grows with the session.
A block may also carry any number of reminder pairs.

## Options
- **Cap the tolerated union per request**: a long, honest session hits it from re-sent history.
- **Cap the tolerated hashes not tolerated before**, against a memory of admitted requests.
- **Lower the per-block threshold**: blocks honest relays, does not stop splitting.

## Decision
- `novel_tolerated_hit`: a request whose tolerated hashes not in the relay memory number
  `NEW_TOLERATED_KGRAM_THRESHOLD` (3 × 64 = 192) or more is blocked, location `relay kgrams=N`.
- Only admitted requests add their tolerated hashes to the memory. In a dev session it persists
  per lineage in `relay-hashes.txt` beside the echo file (same store rules), never merged into
  echo. Elsewhere it is in memory only. A failed save is ignored; it only makes later requests
  stricter.
- A block with more than `MAX_REMINDERS_PER_BLOCK` (32) reminder pairs gets no reminder budget:
  the whole block is scanned strictly.

## Consequences
- ✅ One request can no longer carry a hidden file split into many relay blocks.
- ✅ Re-sent history costs nothing, so long sessions and restarts are not blocked.
- ⚠️ A leak spread over many requests, each under 192 new k-grams, still passes.
- ⚠️ Tolerated hashes stayed exempt from the raw pass body-wide (ADR 0026); ADR 0030 binds
  them to relay spans.
