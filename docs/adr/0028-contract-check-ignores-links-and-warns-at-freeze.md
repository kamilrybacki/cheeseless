---
status: superseded by ADR-0034 (proposed)
date: 2026-12-05
reviewers: [claude-opus-5-5]
---
# 0028. The contract check ignores links, and freeze warns on an empty contract

## Context
ADR 0025 made smoke depend on `has_public_tests(acc_root)`, and left two follow-ups. The
check used `rglob` plus `is_file()`, so a symlinked `.py` or directory counted according to
whatever it pointed at when the gate ran, and how `rglob` treats symlinked directories has
changed between Python versions. And freeze still accepted an empty public contract silently.

## Options
- **Refuse to freeze an empty public contract**: strands lineages already frozen that way
  (ADR 0025), and some tasks keep every test hidden on purpose.
- **Warn at freeze, keep accepting it.**
- **Resolve links inside the tree**: still depends on the filesystem at gate time.

## Decision
- `has_public_tests` walks with `Path.walk(follow_symlinks=False)` and counts only regular,
  non-link `.py` files. A symlinked `contract` directory counts as no contract.
- `cheeseless freeze --approve` (attended and `--auto`) reads the proposal's acceptance tree
  and, when `contract/` holds no `.py`, prints a warning on stderr *before* the approval and
  its presence challenge, and adds `warnings` to the JSON result. The freeze still proceeds.
- The check is advisory: if it cannot read the proposal or tree, it says so on stderr and the
  approval reports its own errors.

## Consequences
- ✅ The smoke decision depends on the frozen tree alone.
- ✅ The operator learns before confirming that every gate call will spend a hidden run.
- ⚠️ A warning can be ignored; a refusal remains possible later as a per-project opt-in.
