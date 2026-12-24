---
status: accepted; one [sandbox] table for every box since ADR-0034 (proposed)
date: 2026-12-02
reviewers: []
---
# 0020. Give build and candidate runs an operator-declared toolchain

## Context
Build and candidate sandboxes (ADR 0003) see only `/usr`, `/bin`, `/lib*` and the workdir, with
no network, so a project with tools elsewhere (uv Python, a toolchain in `$HOME`) cannot build
or run. `criteria.yaml` is untrusted and cannot decide what the host exposes.

## Options
- **Contract-declared mounts** (rejected: agent-written, could read host data) or **wider
  SYSTEM_DIRS** (rejected: per-machine paths, reaches every project).
- **Operator-declared named toolchain** in `toolchains.toml`, trusted like `launchers.toml`.

## Decision
Operator-declared named toolchain; see `docs/toolchains.md` for the format and a uv example.
- Mounts `{host, inside, mode}`, PATH prepends and extra env, for the `build` and `candidate`
  bubblewrap profiles only. The reference run and the hidden-test runs (CI judge, freeze,
  promote) go through the candidate profile, so they get it too. `author`, `agent` and
  `reviewer` profiles get none. The network stays unshared; the candidate overlay is unchanged.
- Config file: same trust rules as `launchers.toml`. Unknown keys are refused.
- Selection: `--toolchain NAME`, else `CHEESELESS_TOOLCHAIN`, else the file's `default`. One
  loader serves dev, CI judge and CI branch, so hidden tests use the dev toolchain.
- `inside` is strictly under `/opt/toolchain/` and need not equal `host`. Mode is `ro` or
  `overlay` (host as lower layer, writes land in a discarded tmpfs, host never written).
- Host paths are checked fail-closed on their realpath: must exist; `/`, `/proc`, `/dev`,
  `/sys`, `$HOME` and its ancestors, and anything equal to or containing the trusted store,
  the repo or protected paths are refused. Subdirectories of `$HOME` are allowed.
- Env goes through `check_env_entry`; `PATH` only via `path` (inside paths, prepended).
  Toolchain env beats contract env.

## Consequences
- ✅ Tools outside `/usr` work with no agent-controlled input; nothing is language-specific.
- ⚠️ Project code reads everything mounted. Selection is per process, not per lineage.
  `overlay` is not strictly read-only.
- ⚠️ Artefacts embedding the workdir path (editable installs) break between build and
  candidate runs; use `--no-editable`.
