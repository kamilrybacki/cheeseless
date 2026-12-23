# How cheeseless works

A coding agent that can see its acceptance tests can satisfy the tests instead of the spec.
cheeseless keeps them apart: one agent writes hidden tests from a spec, another writes the
program and is told only which criteria fail. A third writes a throwaway program from the spec
alone, so a test that contradicts the spec is caught before it blocks anyone.

## Who does what

| Name | Who it is | What it can see |
| --- | --- | --- |
| **operator** | whoever drives: the agent you talk to, or you at a terminal | the spec, results per criterion, questions; tests only on request |
| **test writer** | an agent in a box | the spec, the project, the hidden tests, how programs fail them |
| **reference** | an agent in a box | the spec and the project |
| **coder** | an agent in a box | the spec and the project |

Agents never connect to each other or to cheeseless. A turn is a plain process: it starts with
its mail on stdin, works, and exits. Everything it wants to say is a file it leaves behind.

```
 you ── operator agent ── cheeseless (CLI or MCP) ── host
                                                      │  one journal, one next step
                                 ┌────────────────────┼─────────────────────┐
                            test writer            reference              coder
                             (a box)                (a box)              (a box)
```

## The next step is the first stale fact

There is no phase machine. The journal records facts, and each fact names what it was computed
from. `next_step` returns the first one that is missing or out of date, the way `make` does:

1. The test writer has mail, or has not seen the current spec → **its turn**
2. These tests were not checked → **check**: valid, red on the starting code, red on a program
   that does nothing
3. The reference has mail, or has not seen the current spec → **its turn**
4. These tests were not run on this reference → **crosscheck**, twice, so flaky tests show
5. These tests are not locked → **lock**, once the operator approves
6. The coder has mail, or has not seen the current spec → **its turn**
7. This code was not judged by these tests → **judge**
8. It passed → **publish** a branch with the code and the tests

Changing a test makes facts 2, 4, 5 and 7 stale by itself. Nothing has to be reset, resumed or
invalidated by hand, and a crash costs at most the check that was running. A turn outlives a
crash of the host: the journal says that it was started, and the next run waits for it before
anything else happens. Every loop is bounded by a turn limit; running out means a pause for the
operator, never an endless argument.

## Mail

Each role has one inbox, and mail is the only way information moves. A role with mail gets a
turn, and its prompt is that mail.

| From | To | When |
| --- | --- | --- |
| host | test writer | the check found problems; the reference fails a test (with full output); a criterion keeps failing |
| host | coder | the verdict: which criteria fail, and the hint their tests carry |
| coder, reference | test writer | `/outbox/question.md`: the spec is unclear or contradicts itself |
| test writer | coder, reference | `/outbox/answer.md`, or simply a clearer spec |
| test writer | operator | `/outbox/question.md`: only a person can decide |
| operator | anyone | `cheeseless tell ROLE "..."` |

A question is answered before anything is judged, so asking costs no round. When the test writer
changes the spec, every role that worked from the old one gets a turn with the difference.

## What keeps the tests hidden

**They are not there.** Until the task is published, hidden tests exist only in the host's state
directory. No box but the test writer's and the test runner's mounts them, settings that would
mount that directory are refused, and nothing is pushed anywhere, so there is nothing to find on
disk, in git history or on the network.

**One barrier.** Text that crosses from the hidden side to the public side (an answer, a hint, a
change to the spec, a message from the operator) passes `barrier.quoted`, which looks for
values and names that occur only in hidden files. A hit is returned to its author to rephrase.
It never stops a session.

**Bounded disclosure.** A coder learns pass or fail per criterion plus hints the test writer
wrote for the public. About a third of the tests are held back: they decide the verdict, but a
coder is told only that a held-back check of a criterion failed.

**Boxes.** Every agent, build, test run and program run is a bubblewrap box with its own
namespaces, no capabilities and no network except an allowlist of hosts for agents.

What this does not cover: a sandbox escape (boxes run as your user), and a model that remembers
tests published for an earlier task.

## A failure of the machine is never a failure of the code

`SandboxError` means the box did not start or this host is misconfigured. It is retried, then
shown to the operator. It never becomes a verdict and never reaches a coder. A turn that crashes
or runs out of time is repeated from the files it left; after three in a row the loop pauses.

## Two kinds of adapters

**Drivers** know how to talk to an agent's CLI without a terminal: which flags, how to resume a
session, how to read its output. Built in: `claude`, `codex`, and `command` for anything that
reads a prompt on stdin.

**Engines** decide where a turn's process runs. cheeseless hands an engine one self-contained
command line; the box, the prompt and the result do not depend on the engine. Built in:
`process`, `herdr`, `tmux`, `command` (any launcher, as a template) and `manual` (your own
orchestrator starts it). See [engines.md](engines.md).

## Files

```
~/.local/state/cheeseless/<repository>/<task>/
  journal.jsonl     every finished step, one line each: the only source of truth
  store.git/        versions of tests and code (your repository is read-only until publish)
  acceptance/       the working copy of the contract and the hidden tests
  work/<role>/      each role's project directory
  home/<role>/      each role's HOME, so sessions resume
  outbox/<role>/    what the role left in its last turn
  turns/0007-coder/ one turn: ticket, prompt, transcript, result
```

## Modules

| Module | Job | I/O |
| --- | --- | --- |
| `contract` | parse `spec.md` and `criteria.yaml`, report every problem | no |
| `state` | fold the journal, `next_step` | no |
| `barrier` | find hidden values quoted in public text | no |
| `prompts` | everything a role is told | no |
| `journal` | the append-only log and the run lock | files |
| `trees` | versions as git trees, workspaces, publishing | git |
| `sandbox`, `egress`, `inside/` | boxes and the allowlist proxy | bubblewrap |
| `suite` | build a program, run the hidden tests against it | boxes |
| `drivers`, `turn` | run one agent turn and record its result | a box |
| `engines/` | start a turn's command line somewhere | per engine |
| `project`, `loop` | carry out steps | all of the above |
| `operator`, `replies` | what the operator can do, and everything it is told | files, the worker |
| `cli`, `mcp` | the same commands for a shell and for an MCP client | the terminal, stdio |
| `doctor`, `ci` | check this machine; judge a published commit | boxes |
