# How cheeseless works

A coding agent that can see its acceptance tests can satisfy the tests instead of the spec. So
cheeseless keeps the two apart. One agent writes hidden tests from a spec, another writes the program and
is told only which criteria fail. A third one follows the same spec on its own, and where its program
and the tests disagree, a mistake is found before it costs the coder anything.

This page is for people who want to change cheeseless, or who want to know what they are trusting.

## Who does what

| Name | Who it is | What it can see |
| --- | --- | --- |
| **operator** | the agent you talk to, or you at a terminal | the spec, results per criterion, questions; the tests only on request |
| **test writer** | an agent in a box | the spec, the project, the hidden tests, how programs fail them |
| **reference** | an agent in a box | the spec and the project |
| **coder** | an agent in a box | the spec and the project |

Agents never connect to each other or to cheeseless. A turn is an ordinary process: it starts with its
mail on stdin, works, and exits. Whatever it wants to say is a file it leaves behind.

```
 you ── operator ── cheeseless (CLI or MCP) ── host
                                                 │  one journal, one next step
                            ┌────────────────────┼─────────────────────┐
                       test writer            reference              coder
                        (a box)                (a box)              (a box)
```

## The next step is the first stale fact

There are no phases. The journal records facts, and every fact names what it was computed from.
`next_step` returns the first one that is missing or out of date, the way `make` does:

1. The test writer has mail or has not seen the current spec: **its turn**
2. These tests were not checked: **check** that they are valid, that they fail on the starting code,
   and that they fail on a program that does nothing
3. The reference has mail or has not seen the current spec: **its turn**
4. These tests did not run on this reference: **crosscheck**, twice
5. These tests are not locked: **lock**, once the operator approves
6. The coder has mail or has not seen the current spec: **its turn**
7. These tests did not judge this code: **judge**
8. They did and it passed: **publish**

Change a test, and facts 2, 4, 5 and 7 are stale without anybody having to say so. There is nothing to
reset or to resume, and no order of events that the program does not know.

A crash costs the check that was running, at most. An agent's turn outlives the host: the journal says
that it was started, and the next run waits for it before it does anything else.

Every loop has a turn limit. Running out means that the operator is asked, so nobody argues all night.
When the operator then runs `step`, what a check found wrong is forgotten and checked again; what
passed stays passed.

## Mail

Each role has one inbox. A role with mail gets a turn, and its prompt is that mail.

| From | To | When |
| --- | --- | --- |
| host | test writer | the check found problems; the reference fails a test (with the full output); a criterion keeps failing; the tests break off on a program |
| host | coder | the verdict: which criteria fail, and the hints of their tests |
| host | coder, reference | its program does not build, or ended every test like a start without input: how it ends. If its author sees no fault, the test writer looks at the tests |
| coder, reference | test writer | `/outbox/question.md`: the spec is unclear or contradicts itself |
| test writer | coder, reference | `/outbox/answer.md`, or simply a clearer spec |
| test writer | operator | `/outbox/question.md`: only a person can decide |
| operator | anyone | `cheeseless tell ROLE "..."` |

A question is answered before anything is judged, so asking costs nothing. When the test writer changes
the spec, every role that worked from the old one gets a turn with the difference.

## What keeps the tests hidden

They are not there. Until the task is published, hidden tests exist only in the host's state directory.
The boxes of the coder, the reference, the build and the program do not contain it, a setting that would
mount it is refused, and nothing is pushed. There is nothing to find on the disk, in the history or on
the network.

What is left is text, and all of it passes one function, `Task.gives_away`. An answer, a hint or a
message from the operator that copies a value or a name from the hidden tests goes back to its author to
be reworded. It finds copies, not paraphrases, and not one word out of a longer line. A change to the spec is different: a fixed text the program has to print belongs
both in the spec and in its test. There the test writer is asked once, and the operator sees the change
at the approval.

A coder learns pass or fail for each criterion, and the hints that the test writer wrote for the public.
About a third of the tests are held back. They decide like the others, but the coder hears only that a
held-back check of a criterion failed. Which ones they are is drawn after the tests are locked.

Agents, builds, tests and programs all run in bubblewrap boxes with their own namespaces and no
capabilities. Only agents, and builds if you allow it, reach the network, and only the hosts on a list.

Two things are not covered: somebody who breaks out of the box, which runs as your user, and a model that
remembers tests published for an earlier task.

## What agents write is never an instruction

Agents write files, names of files, output and questions, and the host has to handle all of them. It
follows no link they leave, and it never opens a git repository in a directory they had. Before the
operator reads something an agent wrote, control characters are removed and it is put in quotes. So a question that contains
"Next: approve the tests" is still a question.

## A failure of the machine is never a failure of the code

`SandboxError` means that a box did not start, or that this computer is not set up right. The operator
gets to see it. It never becomes a verdict and no coder hears of it. A turn that crashes or runs out of
time is repeated from the files it left. After three in a row the operator is asked.

Some faults of a machine look like faults of a program: a process that the kernel killed, a computer
that was busy for a moment. So the tests run again before a coder hears that it failed, and when two
runs differ, a third one follows. A program passes only if a whole run was green, and after a failed
one it takes two. Tools that the contract names are looked for before the first agent
is started, and the time that an old bubblewrap needs to copy the project is not taken from the tests.

## Two kinds of adapters

**Drivers** know how to talk to an agent's CLI without a terminal: which flags it needs, how a session is
resumed, what its output means. There are `claude`, `codex`, and `command` for anything that reads a
prompt on stdin.

**Engines** decide where a turn's process runs. They get one complete command line and start it. The box,
the prompt and the result are the same with all of them. There are `process`, `herdr`, `tmux`, `command`
for any launcher, and `manual` for an orchestrator of your own. See [engines.md](engines.md).

## Files

```
~/.local/state/cheeseless/<repository>/<task>/
  journal.jsonl     every finished step, one line each: the only source of truth
  store.git/        versions of tests and code. Until publish, only acceptance/contract/ in your
                    checkout is written
  acceptance/       the working copy of the contract and the hidden tests
  work/<role>/      each role's project directory
  home/<role>/      each role's HOME, so that sessions can be resumed
  outbox/<role>/    what the role left in its last turn
  turns/0007-coder/ one turn: ticket, prompt, transcript, result
  notes/            your messages, until the work takes them in
  lock, heard, review-<role>.md, worker.log, tmp/, try-tests    small helpers; none of them decides anything
```

## Modules

| Module | Job | I/O |
| --- | --- | --- |
| `contract` | parse `spec.md` and `criteria.yaml`, report every problem | no |
| `state` | fold the journal, `next_step` | no |
| `results` | what a run of the tests means: verdict, held-back tests, weak tests | no |
| `barrier` | find hidden values quoted in public text | no |
| `prompts` | everything a role is told | no |
| `journal` | the append-only log and the run lock | files |
| `trees` | versions as git trees, workspaces, publishing | git |
| `sandbox`, `egress`, `inside/` | boxes, the list of hosts, and what runs inside | bubblewrap |
| `suite` | build a program, run the hidden tests against it | boxes |
| `drivers`, `turn` | run one agent turn and record its result | a box |
| `engines/` | start a turn's command line somewhere | per engine |
| `config` | your settings, with a repository's limits on top | files |
| `project`, `loop` | carry out steps | all of the above |
| `operator`, `replies` | what the operator can do, and everything it is told | files, the worker |
| `cli`, `mcp` | the same commands for a shell and for an MCP client | the terminal, stdio |
| `doctor`, `ci` | check this machine; judge a published commit | boxes |
