# Architecture Decision Records

Only critical, long-lived decisions live here. Use [`template.md`](template.md). The working notes
behind 0001 to 0032 (ledger, plans, reviews) are in the history, at commit `51c8791`.

| ADR | Decision | Status |
|-----|----------|--------|
| [0001](0001-threat-model-and-trust-boundaries.md) | Trust the host side only; gated agent and its code are hostile | accepted |
| [0002](0002-snapshot-projection.md) | Snapshot projection instead of worktrees; one repo, sparse-checkout | accepted; the sparse checkout is superseded by ADR-0035 (proposed) |
| [0003](0003-process-boundary-and-sandbox.md) | Own bwrap sandbox, throwaway overlay, trusted runner, fail closed | accepted; the seccomp filter and the separate host runner are superseded by ADR-0034 (proposed) |
| [0004](0004-contract-proto-mcp-uds.md) | Proto contract, MCP, minimal UDS, HMAC-bound results, no A2A | superseded by ADR-0034 (proposed) |
| [0005](0005-disclosure-policy-and-holdout.md) | Per-criterion pass/fail, per-lineage run budget, stratified holdout | accepted; run budgets, the CI counter and sentinels are superseded by ADR-0035 (proposed) |
| [0006](0006-ci-source-of-truth-and-promote.md) | CI authoritative, promote path allowlist, hooks not a boundary | superseded by ADR-0035 (proposed) |
| [0007](0007-egress-dlp-proxy.md) | Host-side MITM proxy with DLP for all gated egress | superseded by ADR-0035 (proposed) |
| [0008](0008-agent-facing-error-model.md) | One typed agent-facing error and staged disclosure | superseded by ADR-0034 (proposed) |
| [0009](0009-author-and-implementer-roles.md) | Separate author and implementer roles, reference crosscheck, dispute channel | accepted; the dispute channel and lifecycle are superseded by ADR-0034 (proposed) |
| [0010](0010-author-runner-candidate-broker.md) | Reach the candidate from the author sandbox only through a host broker | accepted |
| [0013](0013-interactive-dev-mode.md) | Drive spec, tests and code from one host command, `cheeseless dev` | superseded by ADR-0034 (proposed) |
| [0014](0014-dev-reference-tui-pane.md) | Run the dev-mode reference as a visible TUI in a second pane | superseded by ADR-0034 (proposed) |
| [0015](0015-strength-review-record.md) | Gate auto-freeze on a stored, bound strength-review record | superseded by ADR-0034 (proposed) |
| [0016](0016-strength-review-substitutes-human-approval.md) | A strength review replaces the operator's strength review, not the executable checks; bounded, not safe | superseded by ADR-0034 (proposed) |
| [0017](0017-attended-approval-tty-challenge.md) | Attended operator decisions (approve, resolve, recover-finish, sensitive promote, auto-freeze opt-in) need a typed challenge on the controlling terminal | superseded by ADR-0034 (proposed) |
| [0018](0018-blocking-author-check-in-ci.md) | A definite author-check failure fails the CI gate on spec/ PRs; an unavailable check only warns | superseded by ADR-0035 (proposed) |
| [0019](0019-view-only-role-relay.md) | Relay every role to a GUI pane; only the test writer pane takes input | superseded by ADR-0036 (proposed) |
| [0020](0020-sandbox-toolchain-mounts.md) | Give build and candidate runs an operator-declared toolchain | accepted; one [sandbox] table for every box since ADR-0034 (proposed) |
| [0021](0021-operator-contract-limits.md) | Let the operator set contract text limits and bind them into the contract identity | superseded by ADR-0034 (proposed) |
| [0022](0022-view-only-first-prompt-and-reference-cancel.md) | Start view-only agents with a host-built prompt and let the operator cancel a reference attempt | superseded by ADR-0034 (proposed) |
| [0023](0023-view-only-permission-profile.md) | Let a view-only agent run without permission dialogs, chosen per launcher | superseded by ADR-0034 (proposed) |
| [0024](0024-implementer-toolchain-and-smoke-criterion.md) | Give the implementer the toolchain and name the failing criterion on a smoke failure | superseded by ADR-0034 (proposed) |
| [0025](0025-empty-public-contract-makes-smoke-vacuous.md) | An empty public contract makes the smoke step vacuous | superseded by ADR-0034 (proposed) |
| [0026](0026-system-relay-tolerance.md) | Give a mid-conversation system text block the tool_result budget | superseded by ADR-0035 (proposed) |
| [0027](0027-user-text-system-reminder-relay.md) | Give the inside of a user text's system-reminder span the tool_result budget | superseded by ADR-0035 (proposed) |
| [0028](0028-contract-check-ignores-links-and-warns-at-freeze.md) | The contract check ignores links, and freeze warns on an empty contract | superseded by ADR-0034 (proposed) |
| [0029](0029-relay-aggregate-and-reminder-caps.md) | Cap new relay k-grams per request and reminder pairs per block | superseded by ADR-0035 (proposed) |
| [0030](0030-relay-tolerance-bound-to-relay-bytes.md) | Bind raw-pass tolerance to the relay bytes it was counted in | superseded by ADR-0035 (proposed) |
| [0031](0031-chat-rendered-role-event-views.md) | Render the test writer and coder as view-only chat sub-threads from a role-event stream | superseded by ADR-0034 (proposed) |
| [0032](0032-resume-restores-author-draft-by-generation.md) | An explicit `dev --resume` restores the author draft, bound to a session generation | superseded by ADR-0034 (proposed) |
| [0034](0034-host-computes-the-next-step.md) | Run each agent turn as a process and let the host compute the next step from facts | proposed |
| [0035](0035-hidden-tests-stay-on-the-host.md) | Keep hidden tests off the network until publish, and drop traffic inspection | proposed |
| [0036](0036-engines-only-start-a-command.md) | Let an engine only start a command line; keep box, prompt and result out of it | proposed |

0011, 0012 and 0033 are not in this list: they were never merged.
