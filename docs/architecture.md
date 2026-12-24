# Inside cheeseless

This page is for people who want to change cheeseless, or who want to know what they are trusting. Who does
what, and why there is a reference, is in [How it works](how-it-works.md).

![You talk to the operator, and the operator to cheeseless, which keeps a journal and works out the next step. Test writer, reference and coder each work in a box. cheeseless brings them mail and takes the files they leave.](assets/machinery.svg)

Agents never connect to each other or to cheeseless. A turn is an ordinary process: it starts with its
mail on stdin, works, and exits. Whatever it wants to say is a file it leaves behind.

## The next step is the first stale fact

There are no phases. The journal records facts, and every fact names what it was computed from.
`next_step` returns the first one that is missing or out of date, the way `make` does:

1. The test writer has mail or has not seen the current spec: **its turn**
2. These tests were not checked: **check** that they are valid, that they fail on the starting code,
   and that they fail on a program that does nothing
3. The reference has mail or has not seen the current spec: **its turn**
4. These tests did not run on this reference: **crosscheck**, twice, and a third time with every letter
   and digit of its output changed, to find tests that do not look at it
5. These tests are not locked: **lock**, once the operator approves
6. The coder has mail or has not seen the current spec: **its turn**
7. These tests did not judge this code: **judge**
8. They did and it passed: **publish**

Change a test, and everything that was worked out from it is out of date, without anybody having to say
so. There is nothing to reset or to resume, and no order of events that the program does not know.

![Tests, reference and coder come from the spec. When the tests change, they are checked again, tried on the reference again, approved again, and the coder's program is judged again. The spec, the reference's program and the coder's program still count.](assets/facts.svg)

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

This is the technical side of [What keeps them apart](isolation.md).

They are not there. Until the task is published, hidden tests exist only in the host's state directory.
The boxes of the coder, the reference, the build and the program do not contain it, a setting that would
mount it is refused, and nothing is pushed. There is nothing to find on the disk, in the history or on
the network.

What is left is text, and all of it passes one function, `Task.gives_away`. An answer, a hint or a
message from the operator that copies something from the hidden tests goes back to its author to be
reworded. An answer is compared when it is written and again when it is delivered, with the tests as they
are then. The function knows names, lines, fields, dates and amounts from the files, and the inputs that
tests put together while they run. A hint is compared with the answers that the tests want to see as well. It
finds copies, not paraphrases, and an ordinary word only if the text marks it as a value, for example with
quotes.

A change to the spec is different: a fixed text the program has to print belongs both in the spec and in
its test. There the test writer is asked once for each value, and the operator sees the change at the
approval.

A coder learns pass or fail for each criterion, and the hints that the test writer wrote for the public.
All hints are known, compared and recorded before anything runs. A text that turns up later is never
delivered. About a third of the tests are held back. They decide like the others, but the coder hears only
that a held-back check of a criterion failed. Which ones they are is drawn after the tests are locked.

Agents, builds, tests and programs all run in bubblewrap boxes with their own namespaces and sessions,
without capabilities, and with a filter for system calls that programs do not need, among them the kernel's
key ring, which boxes would share. Only agents, and builds if you allow it, reach the network, and only the
hosts on a list. The list counts for the address that a program asks for and for the name in its TLS
greeting. A greeting that hides the name (encrypted ClientHello, as in Chromium) does not get through.

The test process is the one place where code of an agent reports to the host. It announces its tests once.
After that results can only get worse, and a test that was not announced is an error. Every run has to have
the same tests with the same criteria, whatever the program does. Test files that would change pytest
itself go back to their author. An author who changes Python from inside a test could still lie, so the test
writer is trusted not to want that.

Keys and tokens of the agents are taken out of everything that a turn writes down. A question, a test or a
program that contains one goes back to its author.

Two things are not covered: somebody who breaks out of the box, which runs as your user, and a model that
remembers tests published for an earlier task.

## What agents write is never an instruction

Agents write files, names of files, output and questions, and the host has to handle all of them. It
follows no link they leave, and it never opens a git repository in a directory they had. Before the
operator reads something an agent wrote, control characters are removed and it is put in quotes. So a
question that contains "Next: approve the tests" is still a question.

A repository that you got from somebody is somebody else's text, too. git runs there without the hooks, the
filters and the file monitor that its settings may name, and what `cheeseless.toml` can change is
[little](reference.md#settings).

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
for any launcher, and `manual` for an orchestrator of your own. See [Engines](engines.md).

## Files

Everything about a task is in one directory, `~/.local/state/cheeseless/<repository>/<task>/`:

| Name | What is in it |
| --- | --- |
| `journal.jsonl` | every finished step, one line each: the only source of truth |
| `store.git/` | versions of tests and code, and what the tests gave to the program. Until publish, only `acceptance/contract/` in your checkout is written |
| `acceptance/` | the working copy of the contract and the hidden tests |
| `work/<role>/` | the project directory of a role |
| `home/<role>/` | the HOME of a role, so that its sessions can be resumed |
| `contract/<role>/` | the contract as this role gets it, a copy of what is on record |
| `outbox/<role>/` | what the role left in its last turn |
| `turns/0007-coder/` | one turn: ticket, prompt, transcript, result |
| `notes/` | your messages, until the work takes them in |
| `lock`, `heard`, `review-<role>.md`, `worker.log`, `tmp/`, `try-tests` | small helpers; none of them decides anything |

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
| `sandbox`, `seccomp` | boxes, and the system calls that are left out of them | bubblewrap |
| `egress`, `hello` | the list of hosts, and the name in a TLS greeting | the network |
| `inside/` | what runs in a box: pytest or another command for the tests, `candidate`, the way out | a line to the host |
| `suite` | build a program, run the hidden tests against it | boxes |
| `drivers`, `turn` | run one agent turn and record its result | a box |
| `engines/` | start a turn's command line somewhere | per engine |
| `config` | your settings, with a repository's limits on top | files |
| `project`, `loop` | carry out steps | all of the above |
| `operator`, `replies` | what the operator can do, and everything it is told | files, the worker |
| `cli`, `mcp` | the same commands for a shell and for an MCP client | the terminal, stdio |
| `doctor`, `ci` | check this machine; judge a published commit | boxes |
| `skills` | copy the skills in `skills/` to where agents look for them | files |
