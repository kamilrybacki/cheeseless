<p align="center">
  <img src="docs/assets/cheeseless-logo.png" alt="cheeseless: agent countermeasures" width="360">
</p>

# cheeseless

**Acceptance tests a coding agent cannot see, edit or game.**

AI agents can write whole programs. To find out whether a program does what you asked for, you test
it. If the agent can see the tests, there is a shortcut: it can write a program that pleases the tests.
Everything is green, and the program still does not do its job. That is called
[gaming the tests](docs/gaming.md).

With cheeseless one agent turns your description into tests, and another agent writes the program. The
second one never sees a test. It hears which of your points still fail, and tries again.

![Two agents get what you asked for. One writes the tests, the other writes the program, and there is a wall between them. cheeseless runs the tests on the program, and the coder hears only pass or fail.](docs/assets/idea.svg)

You do not manage these agents. You talk to the one you already use, for example Claude Code. It writes
your wishes down with you, starts the others, brings you their questions and tells you when the
program is ready.

## From a wish to a program

![Six steps: you ask, tests are written, the tests are tried, you approve, the program is written and corrected until it passes, done.](docs/assets/route.svg)

1. **You say what you want.** Your agent turns it into a list of points that can be checked, such as "a
   broken line is reported with its number".
2. **The test writer writes tests** for every point.
3. **The tests are tried.** Another agent, the reference, writes a throwaway program from the same
   description and does not see the tests either. If its program and the tests disagree, one of them is
   wrong or the description is unclear. That gets sorted out before the real work begins.
4. **You approve.** You see how many tests each point has and every change to your description. You can
   read the tests, too.
5. **The coder writes the program.** After each attempt it hears which points pass and which fail, and what
   the test writer has to say about that kind of mistake.
6. **You get a branch**: a version of your project with the new program and its tests in it, on your own
   computer. Look at it, and merge it when you like it.

In one trial run the job was a `report` command for a small script that adds up working hours. The tests
took ten minutes. The reference found four places where the description could be read in two ways, one of
them about Windows line ends. It asked, and 78 seconds later the description was clearer. The coder then
needed 35 seconds, and all 112 tests passed at its first attempt.

## What you can rely on

- **The tests are out of reach.** Until the branch exists they are in a folder on your computer that
  neither the reference nor the coder can open. They are not in your project, not in its history and not
  published anywhere. [What keeps them apart](docs/isolation.md) is tested with every change of cheeseless,
  attacks included.
- **The tests mean something.** For every new point, some of them have to fail on your project as it is
  now and on a program that does nothing. All of them have to pass, twice, on the program of the
  reference.
- **Nobody has to guess.** An agent that finds the description unclear asks, and gets its answer before
  anything is judged. What only you can decide comes to you.
- **You decide.** The coder starts after you have approved the tests. cheeseless does not merge the
  branch and does not push it.
- **You can walk away.** Close the terminal, and the agents go on. Restart the computer, and
  `cheeseless step` picks the work up where it was.

## Start

You need Linux, Python 3.12 or newer, git, [bubblewrap](https://github.com/containers/bubblewrap) and an
agent for the command line that you are logged in to: `claude` or `codex`. For another one, such as Pi, you
add [a few lines of settings](docs/reference.md#another-agent). Your project can be written in any language,
and [so can the tests](docs/reference.md#in-another-language).

```sh
uv tool install git+https://github.com/kamilrybacki/cheeseless
cheeseless init             # writes your settings to ~/.config/cheeseless/config.toml
cheeseless doctor           # checks this computer and says how to fix what is missing
cheeseless skills install   # teaches your agent when and how to use it
```

There is no key to copy. If `claude` or `codex` works in your terminal, cheeseless uses the same login. An
agent gets a copy that is good for one turn, without the part that could renew it and log you out.
[Other agents](docs/reference.md#another-agent) can be added.

Go to your project and tell your agent:

> Run `cheeseless guide` and follow it. I want …

With the [skills](docs/skills.md) installed, "Use cheeseless. I want …" will do.

Your agent can use the command line or MCP, a standard way to plug tools into agents. Codex needs MCP,
because the sandbox of its shell does not let cheeseless start boxes:
`codex mcp add cheeseless -- cheeseless mcp`. In Claude Code it is
`claude mcp add cheeseless -- cheeseless mcp`; other clients take:

```json
{ "mcpServers": { "cheeseless": { "command": "cheeseless", "args": ["mcp"] } } }
```

No agent at hand? Write the description yourself and run `cheeseless run`. It asks you directly.

## What it does not promise

The tests are only as good as the description. The reference finds contradictions. It does not find what
nobody thought of.

The boxes are ordinary Linux programs that run under your name. Whoever finds a hole in bubblewrap or in
Linux itself can get out of them.

Hearing "this point fails" is a little information, and a coder that tries often learns from it.

The tests become public with the branch, if you publish it. A model trained later may have read them.

The agents are the ones you know. What they read goes to the company that runs their model, as it always
does.

## Read on

- [What is test gaming?](docs/gaming.md) The tricks, with examples, and what happens to them here
- [How it works](docs/how-it-works.md): who does what, who sees what, and the words you will meet
- [What keeps them apart](docs/isolation.md): the boxes, how they are tested, and where it ends
- [Using cheeseless](docs/using.md): one feature from the first sentence to the branch
- [Skills](docs/skills.md): what your agent can learn about cheeseless, and a plugin for Claude Code and
  Codex
- [Reference](docs/reference.md): commands, settings, logins, files
- [Engines](docs/engines.md): where the agents run, for example in [Herdr](https://herdr.dev) or tmux
- [CI](docs/ci.md): the same tests on every pull request
- [Inside cheeseless](docs/architecture.md): for people who want to change it, with the rules in
  [AGENTS.md](AGENTS.md)

Apache-2.0.
