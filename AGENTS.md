# AGENTS.md

Instructions for any coding agent working **on** cheeseless. To work **with** it, run
`cheeseless guide`.

cheeseless keeps acceptance tests away from the agent that writes the code. Read
[`docs/architecture.md`](docs/architecture.md) before changing anything: it is short, and it
says why the obvious additions (a phase, a session, a socket) are not there.

## Language

Code, docs, commit messages and CLI output are in English. Use the role names from the architecture
document: operator, test writer, reference, coder.

The README and the first pages of the documentation are for people who have never written a test. Say
"what you asked for" before you say "spec", explain a word where it is first used, and give an example.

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
- Two runtime dependencies: pytest and PyYAML. A third needs a good reason in the pull request.

## Text is an interface

Agents act on what cheeseless prints. An error or a pause says what happened, where, and what to do
next, in plain words, and never only a code.

What an operator does next is written in `guide.md` and in the replies, and only there. The skills in
`src/cheeseless/skills/` say when to use cheeseless, how to prepare for it and what the guide has no room
for. A skill that repeats the guide will contradict it one day.

## Security rules

- Never commit secrets, tokens, host names or personal infrastructure details. This repo is public;
  personal integrations belong in the user's own dotfiles.
- A change to what a box mounts, to egress, to the barrier or to what a coder is told needs a test in
  `tests/isolation` or `tests/e2e/test_attacks.py` that performs the attack, and a case in `sabotage/` that
  takes the protection away and sees that test fail.
- Tests in `tests/isolation` and `tests/acceptance` use the `arena` fixture. It hides random words in the tests of
  the task and looks for them everywhere after each test, and it checks the journal like an auditor.

## Decisions

How it is built and why is in `docs/architecture.md`. A change that goes against it changes that page in
the same pull request.

## Pictures

`docs/_site/pictures.py` draws the pictures in `docs/assets/`. Change them there and run it, so that they
keep one style. No diagrams made of letters.

## Workflow

```
uv sync
uv run ruff check . && uv run ruff format --check .
uv run mypy && uv run lint-imports
uv run pytest -n 4           # needs bubblewrap and tmux; no network, no model, no credentials
uv run pytest sabotage -n 4  # takes one protection away at a time and sees that a test fails
```

- Write the failing test first. Prefer a real git repository, a real box and a scripted agent
  (`tests/e2e/world.py`) over a mock. Keep coverage at 80% or more.
- What the README and `docs/gaming.md` promise has a test in `tests/acceptance`. A new promise needs one, or
  the check there fails.
- Tests never call a paid model. The real `claude` and `codex` CLIs are tested against a fake local API.
- Conventional commits (`feat:`, `fix:`, `docs:` …).
