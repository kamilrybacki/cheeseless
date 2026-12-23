---
status: superseded by ADR-0034 (proposed)
date: 2026-12-04
reviewers: [claude-sonnet-5-5]
---
# 0025. An empty public contract makes the smoke step vacuous

## Context
A frozen task can carry a public contract of only `criteria.yaml` and `spec.md`, with every
test hidden. The smoke step then collects nothing: pytest exits 5, which the runner treats as
an ordinary run with no outcomes, and `smoke_passed` requires at least one outcome. Every
`gate_run` returned `smoke_test_failed` with no criterion id (ADR 0024 only names ids of
collected tests), so no implementation could ever reach the hidden run. One live lineage
logged dozens of such failures before the cause was found.

## Options
- **Refuse to freeze an empty public contract**: right for new tasks, but leaves already
  frozen lineages stuck, and unfreezing needs a fresh operator approval.
- **Treat "collected nothing" as a pass**: would also pass a contract whose tests silently fail
  to collect (a bad path or a broken conftest).
- **Skip smoke when the exported contract holds no `.py` source.**

## Decision
- `app.contract.has_public_tests(acc_root)` is true when `acc_root/contract` holds at least one
  `.py` file at any depth. Both `gate_run` and `ci_judge` run the smoke step only then; otherwise
  they go straight to the budget reserve and the hidden run.
- The rule is based on the frozen tree itself, not on the run result. A contract with
  test source that collects nothing still fails smoke, as before.

## Consequences
- ✅ Tasks whose public contract carries no tests can be gated again.
- ⚠️ Without smoke, every gate call on such a task spends a hidden run from the budget,
  including candidates that do not even start. Run budgets bound this.
- ⚠️ Freeze still accepts an empty public contract; ADR 0028 adds a freeze-time warning.
