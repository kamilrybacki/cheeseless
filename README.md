<p align="center">
  <img src="docs/assets/cheeseless-logo.png" alt="cheeseless: agent countermeasures" width="360">
</p>

# cheeseless

**Acceptance tests a coding agent cannot see, edit or game.**

A coding agent that can read its tests will make the tests pass, which is not always what you asked
for. With cheeseless one agent turns your spec into hidden tests and another writes the program. The
second one hears which criteria fail. It never sees a test.

You talk to neither of them. You talk to the agent you already use, for example Claude Code, and it
becomes the **operator**: it works out the spec with you, starts one stage after another, brings you
the questions, and at the end tells you the name of a branch.

```
 you ── operator ── cheeseless ──┬── test writer   writes hidden tests from the spec
                                 ├── reference     follows the spec alone, to try the tests on
                                 └── coder         writes the program, hears what fails
```

## What a task looks like

Here is the log of a trial run with a language model in every role. The job: add a `report` command
to a small script that sums up working hours.

```
18:40 the task was opened from commit 53ad0e1938
18:50 test writer, turn 1 (#1): finished in 10 min
18:50 the test writer changed the contract, see acceptance/contract
18:50 the host checked the tests: 105 tests for 6 criteria, no problems
18:51 reference, turn 1 (#2): finished in 31 s
18:51 the reference asked the test writer: "# Questions on spec.md …"
18:52 test writer, turn 2 (#3): finished in 78 s
18:52 the test writer answered the reference: "All four are settled in …"
18:52 the test writer changed the contract, see acceptance/contract
18:52 the host checked the tests: 112 tests for 6 criteria, no problems
18:52 reference, turn 2 (#4): finished in 13 s
18:53 the reference's program passes all tests, twice
18:54 the tests were approved by … and locked
18:55 coder, turn 1 (#5): finished in 35 s
18:55 round 1: all 6 criteria pass, held-back tests included
18:55 branch cheeseless/report was made; the coder changed test_worklog.py, worklog.py
```

The interesting line is 18:51. The reference had found four places where the spec could be read in
two ways, one of them about Windows line ends. It asked. The spec was clearer 78 seconds later, and
the coder had not even started.

## What it does for you

The tests stay out of reach. Until the branch exists they are in a directory on your machine that is
in no coder's box. They are not in the repository, not in its history and not on GitHub, so there is
nothing to find.

The tests are tried before they count. For every criterion some have to fail on a program that does
nothing and, unless you said that it works already, on your current code. Then all of them have to
pass, twice, on a program that another agent wrote from the spec alone. A test that contradicts the
spec shows up here, not after the coder's third attempt.

Agents can ask. A coder who is unsure writes to the test writer and gets an answer, or a clearer spec,
before anything is judged. What only you can decide comes to you.

The coder learns little: which criteria pass, which fail, and a hint if the test has one. About a
third of the tests are held back. They count, but all the coder hears is that a held-back one failed.

You keep the last word. The coder starts after you have approved the tests, and you are shown every
change that was made to your spec. cheeseless leaves a local branch. It does not merge or push.

Closing the terminal costs nothing, and neither does a reboot: `cheeseless step` goes on from there.
When something needs you, the work stops and the reply says what it is and what to do.

Any agent can play any role: `claude`, `codex`, or a CLI of your own that reads a prompt on stdin. They
run in the background, in [Herdr](https://herdr.dev) or tmux panes, through a launcher you have, or
your own orchestrator starts them. See [engines](docs/engines.md).

## Start

You need Linux, Python 3.12 or newer, git, [bubblewrap](https://github.com/containers/bubblewrap),
and `claude` or `codex`.

```sh
uv tool install git+https://github.com/kamilrybacki/cheeseless
cheeseless init      # writes ~/.config/cheeseless/config.toml
cheeseless doctor    # checks this machine and says how to fix what is missing
```

The agents work in boxes without a browser, so give them a login that works there:

- For `claude`, run `claude setup-token` and put the token into `~/.config/cheeseless/claude-token`.
  `CLAUDE_CODE_OAUTH_TOKEN` or `ANTHROPIC_API_KEY` also work, if they are set where cheeseless runs.
- For `codex`, log in once with `codex` on this machine, or set `CODEX_API_KEY`.

Then go to your project and tell the agent you talk to:

> Run `cheeseless guide` and follow it. I want …

It can use the command line or MCP. In Claude Code that is
`claude mcp add cheeseless -- cheeseless mcp`; other clients take:

```json
{ "mcpServers": { "cheeseless": { "command": "cheeseless", "args": ["mcp"] } } }
```

No agent at hand? Write the contract yourself and run `cheeseless run`. It asks you directly.

## What it does not promise

A box keeps agents away from your files, but it runs as your user. Whoever can break out of bubblewrap
or the Linux kernel gets past it.

Pass or fail for each criterion is not nothing. A coder with many turns learns something from it.

A model may have seen the tests you published for an earlier task.

And the tests are only as good as the spec. The reference finds contradictions. It does not find
what nobody thought of.

## Read on

- [Using cheeseless](docs/using.md) follows one feature from the first sentence to the branch
- [Reference](docs/reference.md): commands, MCP tools, the contract, tests, settings, files
- [Engines](docs/engines.md): where agents run, and how to add another place
- [CI](docs/ci.md): the same tests on every pull request
- [Architecture](docs/architecture.md): how it works and why, with the [decisions](docs/adr/README.md)
- [AGENTS.md](AGENTS.md): rules for contributors, human or not

Coming from version 0.0? Contracts and tests are read as they are, except that a criterion now needs
two tests or more. Tasks that were running do not carry over. The proxy that read traffic, the MCP
server inside the box, the codes to retype, the two GitHub Apps and the private ledger are gone, and
ADRs [34](docs/adr/0034-host-computes-the-next-step.md),
[35](docs/adr/0035-hidden-tests-stay-on-the-host.md) and
[36](docs/adr/0036-engines-only-start-a-command.md) say why.

Apache-2.0.
