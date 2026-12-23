---
status: superseded by ADR-0034 (proposed)
date: 2026-12-05
reviewers: [gpt-6.2-sol]
---
# 0032. An explicit `dev --resume` restores the author's draft, bound to a session generation

## Context
ADR 0013 resumes the author session but the author's uncommitted projection files were lost.
Restoring them must not let a draft outlive its session or reach the coder. This supersedes the
resume clause of ADR 0013's Decision ("`--resume` is author-only", implying an empty projection
on every resume); the rest of ADR 0013 stands.
## Options
- **Clear on fresh start only**: racy, a later `--resume` can restore an old draft.
- **Bind the snapshot to a session generation**: fail closed on any mismatch.
## Decision
- A fresh `dev` start mints a random generation id stored in the dev state. Save and restore
  both take it; a mismatch restores and saves nothing. A state with no generation never
  snapshots.
- The host snapshots the tree under the store's `dev/author/<lineage>` when the author stops
  (locked, atomic, no symlink or hard-link write-through). Only an explicit `--resume` restores
  it. No sandbox mounts it; the coder's projection never reads it.
- Save and restore run only while the lineage's own freeze is open (phase SPEC or TESTS, and
  its own lifecycle not sealed), checked inside the snapshot lock. Approval and `_recover_owned`
  clear the draft under that lock only after the frozen task is published; a rejection keeps it.
- A snapshot also records the projection base (the HEAD commit for an unfrozen author). Resume
  refuses a base mismatch before copying any files and keeps the saved draft.
- A save aborts as a whole on any write failure and keeps the previous snapshot; a file is
  skipped only for policy (unreadable, non-regular, oversized, hard-linked, over budget). The
  swap keeps the old snapshot aside, and the next operation restores it after a crash.
- Launch reuses the preflight generation. Fresh-start cleanup checks it under the snapshot lock.

## Consequences
- ✅ A resumed author keeps its work; a stale or foreign draft is never restored.
- ⚠️ Legacy dev states without a generation lose draft persistence until a fresh start.
## Known limitations
- No fsync before rename: safe against process death, not power loss.
- The save at author stop is skipped while the lineage is approving.
- Untested: an I/O error mid-copy, `adopt_freeze(state=...)`, the clear in `_recover_owned`.
