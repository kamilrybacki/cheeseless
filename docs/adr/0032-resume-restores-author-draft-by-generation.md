---
status: accepted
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
  its own lifecycle not sealed), checked inside the snapshot lock. Approval seals the lifecycle
  before validation and clears the draft under that lock after publishing the frozen task.
  Rejected approvals preserve the draft.
- A snapshot also records the projection base (the HEAD commit for an unfrozen author). Resume
  refuses a base mismatch before copying any files and keeps the saved draft.
- A save aborts as a whole on any failure to write its copy and keeps the previous snapshot;
  skipping a file is only for policy (non-regular, oversized, hard-linked, over budget). The
  swap keeps the old snapshot aside until the new one is in place, and the next operation
  puts it back if the process died in between.
- The host reads the generation once, at preflight, and passes that value to the launch; a
  clear checks the generation under the snapshot lock, so a stale invocation touches nothing.
- A store or filesystem error clears or refuses the restore.

## Consequences
- ✅ A resumed author keeps its work; a stale or foreign draft is never restored.
- ⚠️ Legacy dev states without a generation lose draft persistence until a fresh start.
