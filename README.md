<p align="center">
  <img src="docs/assets/cheeseless-logo.png" alt="cheeseless: agent countermeasures" width="360">
</p>

# cheeseless

**Acceptance tests a coding agent cannot see, edit or game.**

A coding agent that can read its tests will make the tests pass, which is not always what you asked
for. With cheeseless one agent turns your spec into hidden tests and another one writes the program.
The second hears which criteria fail. It never sees a test.

You talk to a third one, the **operator**. It agrees the spec with you, starts one stage after
another, brings you the questions and the approval, and hands you a branch.

```
 you ── operator ── cheeseless ──┬── test writer   writes hidden tests from the spec
        (Claude Code, Codex,     ├── reference     follows the spec alone, to try the tests on
         any MCP client)         └── coder         writes the program, hears what fails
```

## One task

This is the log of a real one. The request was one sentence: add a `report` command to a script
that sums up working hours.

```
18:40 the task was opened from commit 53ad0e1938
18:50 test writer, turn 1 (#1): finished in 10 min
18:50 the test writer changed the contract, see acceptance/contract
18:50 the host checked the tests: 105 tests for 6 criteria, no problems
18:51 reference, turn 1 (#2): finished in 31 s
18:51 the reference asked the test writer: "# Questions on spec.md …"
18:52 test writer, turn 2 (#3): finished in 78 s
18:52 the test writer answered the reference: "All four are settled in …"
18:52 the host checked the tests: 112 tests for 6 criteria, no problems
18:52 reference, turn 2 (#4): finished in 13 s
18:53 the reference's program passes all tests, twice
18:54 the tests were approved by Kamil and locked
18:55 coder, turn 1 (#5): finished in 35 s
18:55 round 1: all 6 criteria pass, held-back tests included
18:55 branch cheeseless/report was made; the coder changed test_worklog.py, worklog.py
```

Look at 18:51. The reference found four places where the spec could be read in two ways, one of them
Windows line ends. It asked, and the spec was clearer 78 seconds later, before the coder had
started.

## What it does

- **Keeps the tests out of reach.** Until the branch exists they are only in a directory on your
  machine that no coder's box contains. They are not in the repository, not in its history and not
  on GitHub.
- **Tries the tests before they count.** They have to fail on your current code and on a program that
  does nothing, and pass twice on a program that another agent wrote from the spec alone.
- **Lets agents ask.** A coder that is unsure asks the test writer and gets an answer, or a clearer
  spec, before anything is judged. What only you can decide comes to you.
- **Says little.** A coder learns pass or fail for each criterion, and a hint if the test has one.
  About a third of the tests are held back: they count, but are only reported as "held back".
- **Leaves the decision to you.** Nothing is locked before you approve the tests, and you see every
  change that was made to your spec. Nothing is merged or pushed.
- **Carries on.** Close the terminal, kill it or reboot: `cheeseless step` goes on from there. When
  something needs you, it stops and says what.
- **Runs any agent anywhere.** `claude`, `codex` or any CLI that reads a prompt on stdin, a different
  one for each role. In the background, in [Herdr](https://herdr.dev) or tmux panes, through your own
  launcher, or started by your own orchestrator.

## Start

You need Linux, Python 3.12 or newer, git, [bubblewrap](https://github.com/containers/bubblewrap)
and at least one of `claude` and `codex`.

```sh
uv tool install git+https://github.com/kamilrybacki/cheeseless
cheeseless init      # writes ~/.config/cheeseless/config.toml
cheeseless doctor    # checks everything, and says how to fix what is missing
```

The agents work in boxes without a browser, so they need a login that works there:

- **claude**: run `claude setup-token` and put the token into `~/.config/cheeseless/claude-token`.
  `CLAUDE_CODE_OAUTH_TOKEN` or `ANTHROPIC_API_KEY` work too, if they are set where cheeseless runs.
- **codex**: log in once with `codex` on this machine, or set `CODEX_API_KEY`.

Then go to your project and tell the agent you talk to:

> Run `cheeseless guide` and follow it. I want …

It can use the command line or MCP. For Claude Code that is
`claude mcp add cheeseless -- cheeseless mcp`, for other clients:

```json
{ "mcpServers": { "cheeseless": { "command": "cheeseless", "args": ["mcp"] } } }
```

If you would rather do it yourself, write the contract and run `cheeseless run`.

## What it does not promise

- A box keeps agents away from your files, but it runs as your user. Somebody who can break out of
  bubblewrap or the kernel is outside of what this protects against.
- Pass or fail for each criterion is little, but not nothing. A coder with many turns learns
  something from them.
- A model may have seen tests that you published for an earlier task.
- The tests are only as good as the spec. The reference finds contradictions. It does not find what
  nobody thought of.

## Read on

- [Using cheeseless](docs/using.md): one feature from the first sentence to the branch
- [Reference](docs/reference.md): commands, MCP tools, the contract, tests, settings
- [Engines](docs/engines.md): where agents run, and how to add a place of your own
- [CI](docs/ci.md): the same tests on every pull request
- [Architecture](docs/architecture.md): how it works and why, with the [decisions](docs/adr/README.md)
- [Rules for contributors](AGENTS.md), human or not

Coming from version 0.0? Contracts and tests are read as they are, though a criterion now needs at
least two tests. Running tasks do not carry over. The proxy that read traffic, the MCP server inside
the box, the codes to retype, the two GitHub Apps and the private ledger are gone. ADRs
[34](docs/adr/0034-host-computes-the-next-step.md), [35](docs/adr/0035-hidden-tests-stay-on-the-host.md)
and [36](docs/adr/0036-engines-only-start-a-command.md) say why.

Apache-2.0.
