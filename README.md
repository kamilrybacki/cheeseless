<p align="center">
  <img src="docs/assets/cheeseless-logo.png" alt="cheeseless: agent countermeasures" width="360">
</p>

# cheeseless

A git-native black-box quality gate for coding agents: locked acceptance tests the agent
cannot see, a sandboxed verifier it can only ask "does my tree pass?", a shared run
budget, egress DLP, and CI as the source of truth.

The docs use plain role names (test writer, reference coder, coder, operator, lock the
tests); [`docs/glossary.md`](docs/glossary.md) maps each to the term the CLI uses.

**Status:** host-side core, authenticated UDS/MCP, isolated host sessions, the egress
DLP proxy, the CI judge, the cross-run CI budget counter and the phase 12 local release
audit are implemented (PR #1–#5 merged at `924d953`), including the phase 11 follow-ups
(baked MCP shim, per-request allow audit, opt-in real-agent E2E). The live GitHub
`P10-6` release gate and the opt-in real-agent E2E have passed (ledger P13-10, P14-2); the
known server-side pull refs and explicit publication approval remain open; see
`planning/handoff.md`. A clean local audit is
not a release-readiness claim.

Usage:
```
cheeseless freeze [--yes] | --approve ID (--as ACTOR | --auto) | --allow-auto
cheeseless run [--worktree PATH] [--json]
cheeseless status [--json]
cheeseless promote [--worktree PATH] [--approve PATH ...]
cheeseless doctor
cheeseless serve-uds --socket PATH --pidns-fd N
cheeseless serve-mcp --uds-socket PATH --task TASK
cheeseless session [--task TASK] [--ro PATH] [--home-seed REL=SRC] [--env K=V] \
    [--evidence-dir NEW_DIR] -- AGENT [ARGS...]
```

Operator decisions need a person at the terminal (ADR 0017): locking the tests
(`freeze --approve ID --as ACTOR`), `dispute resolve`, the test writer's recovery finish step
(`author recover`), `promote --approve` on sensitive paths and
`freeze --allow-auto` each show a random code on the controlling terminal (`/dev/tty`, never
stdin) that you must retype. Piped, headless or terminal-less runs are refused. Headless
operators use the unattended route, `freeze --approve ID --auto` (ADR 0016), which takes no
challenge. The challenge proves terminal interaction, not a human: an agent that drives its own
pty can pass it.

## Launchers: which model a session ran

The model cheeseless records for a launched agent session comes from operator-owned config,
not from a typed label. Declare named launchers in `$XDG_CONFIG_HOME/cheeseless/launchers.toml`
(default `~/.config/cheeseless/launchers.toml`):

```toml
[launchers.claude-sonnet]
command = ["claude", "--model", "claude-sonnet-5-5"]
model = "claude-sonnet-5-5"
```

Names match `[a-z0-9._-]+`; `command` is a non-empty list of strings and `model` a non-empty
string. Select one with `--launcher NAME` on `session`, `dev`, `dev-reference` and
`strength-review --run`: the host runs the configured command and records the configured model.
A command after `--` or a `--reviewer-model` that contradicts the launcher is refused.

A launcher table may also carry a launch profile (`egress_policy`, `ro`, `home_seed`, `env`,
`credential_env`) so any vendor's agent runs unchanged; see `docs/t3-phase-view.md`. The
optional `initial_prompt = "argv"` and `trust = "claude-json"` keys let a view-only agent start
without a prompt or trust dialog (ADR 0022), and `permissions = "claude-bypass"` lets it run
without permission dialogs (ADR 0023). `transcript = "claude-jsonl"` or `"codex-rollout"` lets
the host turn the agent's session file into `cheeseless role-events` (ADR 0031).
`cheeseless dev-reference-cancel --lineage L` cancels a stuck reference attempt.

Read-only host views for T3 threads: `cheeseless dev-events`, `cheeseless gate-report --lineage L`
(verified criterion ids only) and `cheeseless role-events --lineage L --role test-writer|coder
[--follow]` (a role agent's transcript as bounded, redacted JSON lines); see
`docs/t3-phase-view.md`.

- The file is refused unless it is a regular file owned by you that group and others cannot
  write, in a directory that is likewise yours; it is never read from inside the repository.
- Without `--launcher` a session still runs, but no model is recorded, so unattended locking
  of tests (`freeze --auto`) keeps refusing (`author_unknown_launch`). Attended use is unaffected.
- Limit: the file is operator-declared. cheeseless records what you configured and cannot
  verify which model the CLI actually talks to.

## Toolchains: tools outside /usr in the sandbox

Projects whose tools live outside `/usr` (a uv-managed Python, for example) build and run with an
operator-declared toolchain from `~/.config/cheeseless/toolchains.toml`, selected with
`--toolchain NAME` or `CHEESELESS_TOOLCHAIN`. See `docs/toolchains.md` and ADR 0020.

## Real-agent study

A preregistered comparison of naive vs cheeseless runs with real coding agents lives in
[`docs/study/protocol.md`](docs/study/protocol.md). Harness check without any agent:
`uv run --frozen python -m study.run --dry-run --phase pilot`. Results: `docs/study/results.md`. Real pilot setup and commands are in
[protocol Amendment 2](docs/study/protocol.md#amendment-2-2026-11-15-before-any-real-study-run).

## Egress DLP guarantees (phase 8)

- The sandbox has no direct network, DNS or UDP. The only egress path is a per-session
  UDS mounted into the sandbox and exposed to clients as loopback `HTTPS_PROXY` through a
  tiny in-sandbox TCP->UDS forwarder; mitmproxy listens on host loopback behind a host
  UDS->TCP bridge.
- Locking the tests (`freeze`) stores digest-only fingerprints: every k-gram hash of the hidden suite minus
  the k-grams of the agent-visible projection (k=24, no winnowing on the protected side),
  plus raw/base64/hex/reversed digests of planted sentinel markers per artifact class.
  Hidden plaintext never enters the trusted-store fingerprint file or the proxy.
- The proxy applies an exact host allowlist (no wildcard/suffix), GET-only registries,
  own package/repo identity denial, server-side tool schema rejection and forced identity
  encoding. Requests and responses (URL, headers, body) are scanned. Bytes already clean
  before a hit may have reached the client; the matching bytes are held back.
- Archives are detected by magic, buffered within caps and recursively inspected in
  memory; they are forwarded only after a clean scan. Encrypted, unsafe-path, symlink,
  over-cap and uninspectable archives are blocked.
- A hit persists a signed `BLOCKED` result, rotates the holdout without changing the task
  id or lineage budget, kills the whole agent process tree and alerts with host, rule and
  fingerprint id only. Public proxy errors are `cheeseless.v1.Error` JSON with
  `X-Cheeseless-Code`.
- Every admitted request is also audited with bounded, non-secret metadata: a stable
  request id, stage (`request_admitted` / `response_clean`), normalised host, method,
  allow decision and rule. Paths, queries, headers, bodies, tokens and exception text
  have no field. An audit write failure fails the request (or session, once response
  bytes are already out) closed. See [`docs/egress-audit.md`](docs/egress-audit.md).

Residual limits (ADR 0001/0007 and ledger P8-9): paraphrase/transform leaks below the
k-gram or marker length, theoretical 64-bit rolling-hash collisions, bytes already
forwarded before a mid-stream hit, archive caps are hard blocks, and HTTP upgrades/QUIC
are blocked rather than inspected. Sentinel markers are harvested from the test writer's
hidden artifacts, and locking the tests requires at least two distinct markers per artifact class
that has hidden files. A marker that also appears in the agent-visible projection does
not count and makes the lock refuse.

The staged `cheeseless-mcp` shim has the session's verifier socket and task id baked in
as quoted literals. MCP clients that filter or override `CHEESELESS_SOCKET` and
`CHEESELESS_TASK` still reach the authenticated per-session UDS; the environment cannot
redirect it.

Requires Python >=3.12 and `mitmproxy>=12.3.1,<13` (pinned in `pyproject.toml`).

- Start here: [`planning/handoff.md`](planning/handoff.md)
- Plan: [`planning/implementation-plan.md`](planning/implementation-plan.md)
- Decisions: [`planning/ledger.md`](planning/ledger.md), [`docs/adr/`](docs/adr/README.md)
- Role names in plain words: [`docs/glossary.md`](docs/glossary.md)
- Prompt writers: [`docs/agent-prompting.md`](docs/agent-prompting.md)
- Egress audit: [`docs/egress-audit.md`](docs/egress-audit.md)
- Defence demo: [`docs/demo/README.md`](docs/demo/README.md)
- Effectiveness brief: [`docs/effectiveness.md`](docs/effectiveness.md)
- Release audit: [`docs/release-audit.md`](docs/release-audit.md)
- Agent rules: [`AGENTS.md`](AGENTS.md)

Licensed under Apache-2.0.
