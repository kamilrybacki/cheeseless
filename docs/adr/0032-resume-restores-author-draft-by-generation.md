---
status: accepted
date: 2026-12-05
reviewers: [gpt-6.1-sol]
---
# 0032. An explicit `dev --resume` restores the author's draft, bound to a session generation

## Context
ADR 0013 resumes the author session but the author's uncommitted projection files were lost on
restart. Restoring them must not let a draft outlive its authoring session, reach the coder,
or be saved or restored across sessions. This amends ADR 0013; it supersedes none.

## Options
- **Clear on fresh start only**: racy, a concurrent or later `--resume` can restore an old draft.
- **Bind snapshot to an immutable session generation**: fail closed on any mismatch.
- **Never persist the draft**: the bug stays.

## Decision
- A fresh `dev` start mints a random generation id stored in the dev state. Save and restore
  both take it; the snapshot stores it beside the tree and a mismatch restores nothing and
  saves nothing. A state with no generation never snapshots.
- The host snapshots the tree under the store's `dev/author/<lineage>` when the author stops
  (locked, atomic, no symlink or hard-link write-through, last good snapshot kept on a failed
  publish). Only an explicit `--resume` restores it. No sandbox mounts it; the coder's projection
  never reads it.
- Save and restore run only while the lineage's own freeze is open (phase SPEC or TESTS, and
  its own lifecycle not sealed), checked inside the snapshot lock. A freeze approval clears the
  draft under that lock before publishing, so an in-flight save cannot publish after approval.
- A store or filesystem error clears or refuses the restore.

## Consequences
- ✅ A resumed author keeps its work; a stale or foreign draft is never restored.
- ⚠️ Legacy dev states without a generation lose draft persistence until a fresh start.
