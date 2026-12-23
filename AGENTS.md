# AGENTS.md

Instructions for any coding agent working **on** cheeseless. To work **with** it, run
`cheeseless guide`.

cheeseless keeps acceptance tests away from the agent that writes the code. Read
[`docs/architecture.md`](docs/architecture.md) before changing anything: it is short, and it
says why the obvious additions (a phase, a session, a socket) are not there.

## Language

Code, docs, ADRs, commit messages and CLI output are in English. Use the role names from the
architecture document: operator, test writer, reference, coder.

## Architecture rules

- **The journal is the only state.** A decision is a pure function of recorded facts
  (`state.next_step`). To add a stage, add a fact and say what it was computed from. Do not add
  a phase, a flag file or a second store.
- **A turn is a process.** Never make an agent wait for the host, or the host wait for an agent
  that is alive but silent. Agents get mail on stdin and leave files.
- **A failure of the machine is not a verdict.** Raise `SandboxError`; never turn it into a failed
  test, and never show it to a coder.
- **One barrier.** Text that goes from the hidden to the public side passes `Task.gives_away`. Text
  that an agent wrote is quoted before the operator reads it.
- **Every loop is bounded** by a limit in `state.Limits` and ends in a pause for the operator with a
  sentence that says what to do.
- `barrier`, `contract`, `prompts`, `results` and `state` do no I/O, and engines only start command
  lines. `import-linter` checks both. Do not weaken a contract to make a change pass.
- Two runtime dependencies: pytest and PyYAML. A third needs an ADR.

## Text is an interface

Agents act on what cheeseless prints. An error or a pause says what happened, where, and what to do
next, in plain words, and never only a code.

## Security rules

- Never commit secrets, tokens, host names or personal infrastructure details. This repo is public;
  personal integrations belong in the user's own dotfiles.
- A change to what a box mounts, to egress, to the barrier or to what a coder is told needs a test in
  `tests/e2e/test_attacks.py` that performs the attack and fails without the protection.

## Decisions

- `docs/adr/` holds only critical, long-lived decisions. Every ADR uses
  [`template.md`](docs/adr/template.md), fits in 40 lines and is immutable once accepted. To change
  a decision, write a new one and mark the old one `superseded by ADR-NNNN`. Add it to the index.
- **An ADR is accepted only after a cross-model review.** The author's model may not review its own
  ADR, and at least one reviewer must come from another vendor. Record the reviewer model ids in
  `reviewers`, and address or explicitly reject each finding in the pull request.

## Workflow

```
uv sync
uv run ruff check . && uv run ruff format --check .
uv run mypy && uv run lint-imports
uv run pytest --cov          # needs bubblewrap and tmux; no network, no model, no credentials
```

- Write the failing test first. Prefer a real git repository, a real box and a scripted agent
  (`tests/e2e/world.py`) over a mock. Keep coverage at 80% or more.
- Tests never call a paid model. The real `claude` and `codex` CLIs are tested against a fake local API.
- Conventional commits (`feat:`, `fix:`, `docs:` …).
