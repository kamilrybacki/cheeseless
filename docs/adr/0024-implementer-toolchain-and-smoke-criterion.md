---
status: accepted
date: 2026-12-04
reviewers: [claude-sonnet-5-5]
---
# 0024. Give the implementer the toolchain and name the failing criterion on a smoke failure

## Context
An implementer hit `smoke_test_failed` four times and stalled. Two causes. The stderr tail is
dropped whole when the DLP scan hits (I16, Q51), so the agent saw no detail at all. And its own
sandbox had no `uv`, so it could not run the public contract tests to find the fault itself:
ADR 0020 mounted the toolchain only into the build and candidate runs.

## Options
- **Loosen the DLP drop** so part of the tail survives: weakens a disclosure rule.
- **Mount the toolchain into every agent role**: gives the reviewer and reference tools they
  have no use for.
- **Name the failing public criterion id and mount the toolchain for the implementer only.**

## Decision
- `RunReport.failed_criteria` (valid only with `SMOKE_TEST_FAILED`) carries the public criterion
  ids of every smoke test that did not pass (failed or missing; a collection error or infra cause names none). `decide`
  intersects them with the task's declared criteria and puts the first in sorted order into
  `ErrorDetails.criterion_id`. Only the id travels: no test name, source or output. The id
  survives a dropped tail and reaches the agent over both MCP and UDS.
- `profiles.agent()` takes an optional `toolchain` and adds the same mounts, env and PATH
  entries ADR 0020 gives the build runs. `host_session` passes it for the implementer alone;
  the author, reference and reviewer get none. `BwrapSandbox.toolchain` exposes it.
- Mounts stay read-only (or a discarded overlay) under `/opt/toolchain`. No acceptance or hidden
  path is added.

## Consequences
- ✅ The implementer knows which criterion failed even when the tail is withheld, and can run the
  public tests itself.
- ⚠️ `ErrorDetails` holds one id, so with several failures only the first sorted one is named.
- ⚠️ The implementer now runs operator-declared binaries; the declaration is as trusted as in
  ADR 0020 and is checked once at start-up.
- `ci_judge` is unchanged: it yields a verdict, not an agent-facing error.
- An `overlay` mount gives the implementer a tmpfs-backed write layer over the cache. Writes
  never reach the host and are discarded with the sandbox, but they use memory without a
  cap: the agent session has no memory limit of its own today. Capping it (cgroup or rlimit) is
  future work.
- `host_session` reads the toolchain with `getattr(ctx.sandbox, "toolchain", None)`. A sandbox
  without the property yields no toolchain, which fails closed: the agent gets less, never more.
