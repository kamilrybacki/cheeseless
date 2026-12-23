<p align="center">
  <img src="docs/assets/cheeseless-logo.png" alt="cheeseless: agent countermeasures" width="360">
</p>

# cheeseless

**Acceptance tests a coding agent cannot see, edit or game.**

A coding agent that can read its tests can satisfy the tests instead of the spec. cheeseless splits
the work between agents that never share a file system:

- the **test writer** turns your spec into hidden tests,
- the **reference** writes a throwaway program from the spec alone, so a test that contradicts the
  spec is caught before it blocks anyone,
- the **coder** writes the real program and is told only which criteria fail.

You talk to one agent. It is the **operator**: it agrees the spec with you, starts one stage after
another with cheeseless tools, brings you questions and the approval, and hands you a branch.

```
 you ── operator agent ── cheeseless (CLI or MCP) ──┬── test writer   (a box)
        (Claude Code,                               ├── reference     (a box)
         Codex, any MCP client)                     └── coder         (a box)
```

## Start

Needs Linux, Python 3.12+, git, [bubblewrap](https://github.com/containers/bubblewrap) and at
least one agent CLI, `claude` or `codex`.

```sh
uv tool install git+https://github.com/kamilrybacki/cheeseless
cheeseless init      # writes ~/.config/cheeseless/config.toml with the agents it finds
cheeseless doctor    # checks this machine; every problem comes with its fix
```

The agents need a login that works without a browser:

- **claude**: run `claude setup-token` and put the token into `~/.config/cheeseless/claude-token`,
  or set `CLAUDE_CODE_OAUTH_TOKEN` or `ANTHROPIC_API_KEY` where cheeseless runs.
- **codex**: log in once with `codex` on this machine, or set `CODEX_API_KEY`.

Then, in your project, tell the agent you talk to:

> Run `cheeseless guide` and follow it. I want …

An MCP client gets the same tools and the same guide from `cheeseless mcp`. With Claude Code:
`claude mcp add cheeseless -- cheeseless mcp`. With any other client:

```json
{ "mcpServers": { "cheeseless": { "command": "cheeseless", "args": ["mcp"] } } }
```

Started outside a repository, for example behind an MCP gateway, the server serves any number of
projects: each call then names its repository.

Prefer a terminal? `cheeseless run` drives the same loop and asks you directly.

## The contract

`acceptance/contract/spec.md` says what the program does. `acceptance/contract/criteria.yaml` says
how to run it and names what is checked:

```yaml
task: slug
run: [python3, slug.py]
criteria:
  - id: join
    description: Words are lower-cased and joined with a dash.
  - id: sep
    description: --sep replaces the dash.
```

`regression: true` marks a criterion the project meets already and must keep meeting. `build` is a
list of commands to run first; each gets a box of its own, and what it leaves in the project is
there for the next. `env` sets variables for the build and the program.

## What happens

| Stage | What runs | Ends when |
| --- | --- | --- |
| tests | the test writer; then its tests must be valid, fail on your current code and fail on a program that does nothing | they do |
| reference | a second agent writes the program from the spec; the tests run on it twice | they agree |
| approval | you read a summary, and the tests if you like | you say yes |
| code | the coder; after each turn it hears which criteria fail | everything passes, held-back tests included |
| done | one local branch, `cheeseless/<task>`, with the code and the tests | you review and push it |

Agents talk to each other by mail that the host carries: a coder can ask the test writer what the
spec means and gets an answer, or a clearer spec, before anything is judged. Every loop has a limit and ends
in a pause that says what is needed. Closing the terminal, killing a process or rebooting costs at
most the turn that was running.

[`docs/architecture.md`](docs/architecture.md) explains the design in five minutes.

## Settings

`~/.config/cheeseless/config.toml`. Everything is optional.

```toml
engine = "process"            # process | herdr | tmux | command | manual

[roles]                       # which agent plays which role
test-writer = "claude"
reference = "codex"           # a different model catches more misreadings
coder = "claude"

[agents.claude-fast]          # another way to start a known CLI
driver = "claude"
model = "..."

[sandbox]                     # tools outside /usr that your project needs
mounts = ["~/.local/share/uv"]
```

A repository may add `cheeseless.toml`, but only to set limits, to protect paths from the coder or to
turn the reference off. It cannot choose agents, mounts or hosts.

**Engines** decide where an agent's turn runs: in the background, in a
[Herdr](https://herdr.dev) or tmux pane, through any launcher you have, or by your own
orchestrator. They only start a command line, so isolation and results are the same everywhere.
[`docs/engines.md`](docs/engines.md) lists them and shows how to add one.

## CI

`cheeseless ci` runs the published tests on the published code, with no secrets and no extra apps.
[`docs/ci.md`](docs/ci.md) has the workflow.

## What it does not promise

- Boxes run as your user. A kernel or bubblewrap escape is outside the model.
- A coder learns pass or fail per criterion, plus hints. That is little, not nothing.
- A model may remember tests that were published for an earlier task.
- Tests are as good as the spec. The reference catches contradictions, not omissions.

## Coming from 0.0

The contract format, `@pytest.mark.criterion` and the `candidate` fixture are unchanged, so
existing `acceptance/` directories are read as they are; each criterion now needs at least two
tests. State of running tasks does not carry over. The proxy that inspected traffic, the MCP
verifier inside the box, terminal challenges, the GitHub Apps and the CI ledger are gone:
[ADR 0034](docs/adr/0034-host-computes-the-next-step.md),
[0035](docs/adr/0035-hidden-tests-stay-on-the-host.md) and
[0036](docs/adr/0036-engines-only-start-a-command.md) say why.

Rules for contributors, human or not: [`AGENTS.md`](AGENTS.md). Licensed under Apache-2.0.
