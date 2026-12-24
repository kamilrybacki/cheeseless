# Reference

Everything in one place, to look things up. If you are new here, begin with [How it works](how-it-works.md).

## Commands

Run them anywhere inside the repository. All but the last seven take `--json`.
`cheeseless COMMAND --help` has the details.

| Command | What it does |
| --- | --- |
| `contract [--spec FILE] [--criteria FILE]` | checks the contract, and that its commands exist in a box; with a file (or `-` for stdin) replaces that half first |
| `status` | where the task stands and what to do next |
| `step [--wait S] [--all] [--more]` | starts the next agent's turn with the checks around it and watches for S seconds (90). `--all` goes on until you are needed, `--more` allows more turns after a limit. When the task has stalled, it repeats the check that failed |
| `wait [S]` | watches what is running |
| `tell ROLE TEXT [--force]` | sends a message to `test-writer`, `reference` or `coder`; `-` reads it from stdin |
| `approve ID [--by NAME]` | locks the tests, so that the coder can start. The reply that shows you the tests has their ID. When they change, it changes |
| `assign ROLE AGENT` | gives a role to another agent from its next turn on; not while something is running |
| `stop` | ends what is running; `step` goes on from there |
| `log [-n N] [--turn N] [--hidden]` | what happened, or one turn in full |
| `run [--yes]` | all of it, for a person at a terminal |
| `init` | writes the settings file, and a contract to fill in |
| `doctor` | checks this machine and the settings, starts each agent's CLI in a box and looks for its login. Whether the login is still accepted, only a turn can tell |
| `guide` | prints the instructions for an operator agent |
| `skills [ACTION] [--for WHO] [--force]` | lists the skills for the agent you talk to. The actions `install` and `remove` copy them to where it looks, or take them away, see [Skills](skills.md) |
| `ci [COMMIT]` | judges a commit by the tests it carries, see [CI](ci.md) |
| `mcp [--repo DIR]` | serves the commands as MCP tools over stdio |

Exit codes: 0 fine or done, 1 error, 2 wrong usage. `status`, `step`, `wait` and `run` return 3 when you
are needed. Errors are plain text on stderr, with `--json` too. `ci` has its own: 0 every
criterion passes, 1 something fails, 2 the machine could not find out.

## MCP

`contract`, `status`, `step`, `wait`, `tell`, `approve`, `assign`, `stop`, `log` and `guide` are the
same commands with the same texts. `step` and `wait` return after 45 seconds by default and after 50
at most, because some clients give up on a tool after a minute. The work goes on meanwhile.

Started inside a repository, or with `--repo`, the server serves that one. Started anywhere else, for
example behind a gateway, every tool takes a `repo` argument, so one server is enough for all your
projects.

## What a reply contains

The text and the data say the same. `--json`, and `structuredContent` over MCP, give:

| Key | Meaning |
| --- | --- |
| `task` | the task's name |
| `state` | `no-task`, `ready`, `running`, `needs-operator` or `done` |
| `stage` | `tests`, `reference`, `approval`, `code` or `done` |
| `doing` | what is running, for how long, and the last thing it was seen doing |
| `needs` | nothing, or `kind` and `text`; the kinds are explained in [Using cheeseless](using.md#when-it-stops). An `approval` also has the ID of the `tests`, and `hints`, all that a failing test may tell the coder |
| `happened` | what is new since the last reply, one line each |
| `criteria` | each criterion with `pass`, `fail`, `held` (only held-back tests fail) or `unknown` |
| `branch` | the finished branch, once there is one |
| `next` | what to do now |

`log --turn` adds `transcript` and `said`. Nothing in a reply comes from the hidden tests unless you ask
with `--hidden`. Words that an agent wrote are in quotes or behind `>`, so they cannot pass for an
instruction from cheeseless.

## The contract

`acceptance/contract/spec.md` is free text. `acceptance/contract/criteria.yaml` has these keys. Both have to
be ordinary files in ordinary directories: cheeseless follows no link there, because a repository that you
cloned could have one that leads to your keys.

| Key | |
| --- | --- |
| `task` | a name in lowercase letters, digits and `-`; names the branch too |
| `run` | the command that starts the program, as a list. It runs in `/work`, the top of the project |
| `criteria` | a list of `id` and `description`. Optional: `regression: true` for what works already, and `examples`, a list of `input` and `expected_output` |
| `build` | optional: commands to run first, each a list. Each one gets a fresh box, and what it leaves in the project is there for the next. They have no network, except for the `build_hosts` in your settings |
| `tests` | optional: a command that runs the hidden tests, as a list. Without it they run under pytest, see [below](#in-another-language) |
| `env` | optional: variables for the build and the program |

Every value is read as it is written: `12:30` stays `12:30`, `007` stays `007`, `no` stays `no`.

The test writer can make the spec and the criteria clearer. How the program is built and started, and what runs
the tests, is up to you alone. If it needs something else there, it asks.

## A test

Tests live in `acceptance/hidden/test_*.py` and run under pytest, in a box where the project does
not exist.

```python
import pytest


@pytest.mark.criterion("bad-line")
@pytest.mark.tell("It crashes on a broken line.", when=lambda r: "Traceback" in r.stderr)
@pytest.mark.tell("A line with a missing field is broken, too.")
def test_missing_duration(candidate):
    result = candidate.run(["report"], stdin="2026-12-01 blog\n")
    assert result.returncode == 1
    assert result.stderr.startswith("worklog: line 1: ")
```

- `candidate.run(args, stdin=None, timeout=None)` starts the program in a box of its own, in a fresh
  copy of the project, without network. It returns `returncode`, `stdout`, `stderr` and `stopped`, which
  is empty or says why the program had to be stopped.
- A test proves exactly one criterion. A criterion needs at least two hidden tests, and parametrized
  cases count.
- A test that skips itself or expects to fail is sent back. So is a file that wants to change what pytest
  reports: one with `pytest_*` hooks or `pytest_plugins`, or one that imports `_pytest` or `cheeseless`.
  Fixtures and helper functions are fine.
- Tests in `acceptance/contract/` are public. Only you can put them there, and a coder sees their
  failures in full.

### What a failing test tells the coder

`tell` is a message from the test to the coder, for the moment when the test fails. A test can have as many
as there are ways to get it wrong. They are read from top to bottom, and the first one that fits is
delivered:

- without `when` it always fits;
- with `when` it fits if this is true for the last result that the test got from the program. So
  `when=lambda r: r.stopped` is for a program that hung, and `when=lambda r: not r.stdout` for one that
  said nothing.

A `tell` above a class or in the `pytestmark` of a file counts for all tests in there, after their own. For a
single text there is a short form: `@pytest.mark.criterion("bad-line", hint="A line with ...")`.

These texts are public. All of them are compared with the tests before anything is judged, and one that
repeats an input or an expected output goes back to its author. You read them at the approval. When only
held-back tests fail, the coder gets none of them.

### In another language

Your program can be written in any language, because a test only starts it. The tests can be, too. Name the
command that runs them in `criteria.yaml`:

```yaml
tests: [node, --test, --test-reporter=tap]
```

It starts in a copy of `acceptance/`, in a box without the project and without network. The tools it needs
come from `[sandbox]` in your [settings](#settings). Two things are added: the command `candidate` is your
program, and the variable `RESULTS` names an empty directory.

```js
const { test } = require("node:test");
const assert = require("node:assert");
const { spawnSync } = require("node:child_process");

test("[bad-line] A line with a missing field is broken, too.", () => {
  const input = "2026-12-01 blog\n";
  const result = spawnSync("candidate", ["report"], { input, encoding: "utf8" });
  assert.equal(result.status, 1);
  assert.match(result.stderr, /^worklog: line 1: /);
});
```

- `candidate` takes arguments and input, and prints and exits just as the program does. Variables and files do
  not reach the program. If it had to be stopped, the exit code is 124, and then the test has to fail. Input
  that nobody ends counts as ended after 10 seconds without a word, so give it `< /dev/null` if there is none.
- The name of a test has the criterion in brackets, and after it the text for the coder. The same rules
  apply as for `tell`. The brackets can also stand in the name of a group. Then the coder reads the group's
  text, and the names of the tests in there stay hidden.
- The results have to come as [TAP](https://testanything.org) or as JUnit XML, printed or as `*.xml` files in
  `$RESULTS`. Many test tools know one of the two.
- A report that is missing, that is shorter than announced or that does not fit the exit code is a mistake
  in the tests, and never a pass.

These were tried:

| Tests written | `tests` |
| --- | --- |
| as a shell script that prints TAP | `[sh, hidden/run.sh]` |
| for Node's test runner (22) | `[node, --test, --test-reporter=tap]` |
| in Perl with Test::More (5.38) | `[perl, hidden/slug.t]` |
| for Bats (1.13) | `[bats, hidden]` |

A tool that writes JUnit XML into a file gets the directory like this:
`[sh, -c, 'node --test --test-reporter=junit > $RESULTS/node.xml']`. The TAP reporter of Vitest does not work,
because it writes the tests of a group behind the group.

## Settings

Yours are in `~/.config/cheeseless/config.toml`. All of them are optional.

```toml
engine = "herdr"                    # process (default), herdr, tmux, command, manual
reference = true                    # false: no reference, and you look at the tests yourself
protected = ["deploy/"]             # files and directories the coder may not change, see below

[roles]                             # default: claude, or codex if only that is installed
test-writer = "claude"
reference = "codex"
coder = "claude-fast"

[agents.claude-fast]
driver = "claude"                   # claude, codex, or command: any CLI that reads a prompt on stdin
model = "..."
```

An agent can also have `command` and `args` (how to start it), `env` (names of variables to hand
over), `secrets` (variables whose values are in files), `files` (login files, given to it as private
copies), `hosts` (what it may reach, `name` or `name:port`) and `mounts` (more of your machine,
read-only; not a place that has a login or the socket of a server in it). An agent that
names a `driver` starts from the built-in agent of that name, so you only write what differs. Everybody who
uses your computer can see how a program was started, so keys do not belong in `args`. How agents log in is
[further down](#agents-and-their-logins).

Only HTTPS gets through to a host, and only if the greeting of the connection asks openly for the same name.
Headless Chromium hides that name, so it cannot get out of a box. If your computer reaches the internet by way of
a proxy, set `HTTPS_PROXY` as usual. It may have a user name and a password, and no box gets to see them.

Without a setting of its own the coder is the test writer's agent, and the reference is the coder's.
A task keeps the choice for or against a reference that it was opened with. `cheeseless init` chooses `herdr`
as the engine if it finds it.

`acceptance/`, `.github/`, `.cheeseless/` and `cheeseless.toml` are always protected, in capitals or not, and so
is every `.gitattributes`: with that file git would change others after they were judged. A link that leads
to a protected place counts as well.

```toml
[sandbox]                           # what every box gets besides /usr
mounts = ["~/.local/share/uv"]
path = ["~/.local/share/uv/tools/bin"]
env = { CI = "1" }                  # everybody in a box can read these, so no keys
build_hosts = ["pypi.org", "files.pythonhosted.org"]   # for the contract's build commands only

[limits]
writer_turns = 12                   # turns that failed or that you stopped do not count
reference_turns = 6
coder_turns = 12
retries = 3                         # failed turns in a row before cheeseless asks you
review_after = 2                    # failed rounds before the test writer looks at its own tests
turn_minutes = 45
suite_minutes = 20                  # all tests together, once
build_minutes = 10
call_seconds = 60                   # one start of the program
```

A repository can carry a `cheeseless.toml` with `reference`, `protected` and `[limits]`. It can lower
the number and the length of the agents' turns but not raise them, it can switch the reference off but not
on, and it cannot name agents, mounts or hosts. So a repository you cloned cannot run up your bill or
look at your files. It can change how long its tests may keep your computer busy.

## Agents and their logins

cheeseless starts the `claude` or `codex` that is installed on your computer, and uses the first login it
finds:

1. a variable that is set where cheeseless runs: `CLAUDE_CODE_OAUTH_TOKEN` or `ANTHROPIC_API_KEY` for
   claude, `CODEX_API_KEY` for codex;
2. a file that `secrets` names. For claude that is `~/.config/cheeseless/claude-token`, if you put a token
   from `claude setup-token` there;
3. the login of the CLI itself, from `~/.claude` or `~/.codex`, or from where `CLAUDE_CONFIG_DIR` or
   `CODEX_HOME` says.

Usually that is the third, and you have nothing to do. `cheeseless doctor` says which one it is.

An agent could write its key down, on purpose or by accident. In everything that a turn leaves behind you see
`[secret]` in its place, and a program or a test that contains a key goes back to its author.

Such a login has two parts. One opens the door for some hours or days. The other one gets a new first
part, and works only once. An agent gets the first part, for one turn. The second one never goes into a
box: an agent that used it would log you out. If the first part is about to run out, cheeseless starts
`claude auth status` or `codex doctor` on your computer before the turn, and the CLI renews its login by
itself. If it runs out in the middle of a turn, the turn fails and the agent goes on in the next one.

On a computer where nobody can log in with a browser, use the first or the second way.

### Another agent

Any other CLI can play a role if it reads its task from stdin and works without asking back. Tell cheeseless
once how to start it, where it keeps its login and which addresses it needs. This is [Pi](https://github.com/earendil-works/pi):

```toml
[agents.pi]
driver = "command"
command = ["pi", "-p", "-c", "--offline", "--model", "anthropic/..."]
files = ["~/.pi/agent/auth.json"]       # its login on this computer
hosts = ["api.anthropic.com"]           # all it can reach from its box: the model's address

[roles]
coder = "pi"
```

`-p` makes Pi work without a window, and `-c` lets it go on with its last conversation, so that it remembers its
earlier turns. This was tried with Pi 1.11. For another CLI, look for options of the same kind.

Each turn gets a fresh copy of the `files`, in the same place below its home directory. They are copied as
they are, so leave the address where the CLI renews its login out of `hosts`. Otherwise it could do that
in the box and log you out.

## Files

```
~/.config/cheeseless/config.toml     your settings
~/.config/cheeseless/claude-token    a token for claude, if you want one of its own for cheeseless
~/.local/state/cheeseless/           one directory per repository, one per task inside
```

A task's directory holds the hidden tests, every version of the code, the agents' home directories
and the log. cheeseless refuses a setting that would mount it into a coder's box. Once the branch
exists and the next contract has another `task` name, you can delete it.
[Inside cheeseless](architecture.md#files) lists what is in it.

`XDG_CONFIG_HOME` and `XDG_STATE_HOME` move the first and the last of these. The token is looked for
where it says above, unless `secrets` of the agent names another file.

The directory of a repository is named after its path. If you move or rename a repository while a task
is unfinished, cheeseless does not find the task any more and would start it from the beginning. Rename
the directory too: the `state` line of `cheeseless doctor` shows where it is looking.

## Coming from version 0.0

Contracts and tests are read as they are, except that a criterion now needs two tests or more. Tasks that
were running do not carry over. Agents no longer push their work, so the two GitHub Apps, the private
ledger and their secrets can go. The proxy that read the agents' traffic, the MCP server inside the box and
the codes to retype are gone as well.
