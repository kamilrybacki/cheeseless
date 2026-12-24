---
status: superseded by ADR-0034 (proposed)
date: 2026-12-03
reviewers: [gpt-6.1-sol]
---
# 0021. Let the operator set contract text limits and bind them into the contract identity

## Context
Contract limits are hard-coded in `domain/task.py`: description 500 characters, example text
2000, `spec.md` 65,536 characters, 20 examples per criterion. A real spec broke them only at
`spec_done`, and the gate reported the `ValueError` as a retryable `infra_error` with no detail.

## Options
- **Operator file**: `limits.toml` in the cheeseless config dir, host-read like `launchers.toml`.
- **Contract field**: `limits:` in `criteria.yaml`; the author agent could raise its own limits.
- **CLI flags only**: per command, easy to forget between `spec_done`, freeze and promote.

## Decision
Operator file, because agents cannot write it and it follows the trusted-config rules.
- **Source.** `$XDG_CONFIG_HOME/cheeseless/limits.toml`, via `read_trusted`, never from the
  repository. Optional positive integers `description_chars`, `example_chars`, `spec_chars`,
  `examples_per_criterion`; missing file or key: default; unknown key fails; no ceiling.
- **Identity.** Effective limits that differ from the defaults enter the canonical contract
  bytes, so spec, proposal and freeze digests bind them. All-default limits add nothing, so
  every existing digest and store record stays valid unchanged.
- **Readers.** A working tree is validated against the operator file; a stored or frozen
  contract only against the limits bound in it, never the current file. Changing the file
  before freeze yields a new spec digest (a re-acceptance); a frozen task never changes.
- **Pure domain.** A `ContractLimits` value is passed into parsing; defaults are its only
  constants. Error-reason checks no longer re-apply a description length bound.
- **Errors.** Contract validation raises a dedicated error carrying a content-free diagnostic
  (rule, criterion id when valid, limit, actual length). Every author gate, including the
  `author_check` problem list, returns it as `author_refused` with that diagnostic in structured
  details; all other exceptions keep `infra_error` and are still suppressed.

## Consequences
- ✅ A spec need not be reshaped to fit an arbitrary number; the operator states the bound.
- ⚠️ Accepted risk: no ceiling puts more public text into implementer context; a description
  too big for the 1 MiB UDS response is cut to fit, marked, and named in full only in the spec.
- ⚠️ One repository can be accepted on one host and refused on another. Plan: `planning/`.
