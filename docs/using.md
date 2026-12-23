# Using cheeseless

This page follows one feature from the first sentence to the branch. Commands are written for a
shell. Over MCP the same things are tools with the same names, and `cheeseless guide` prints the
short version that an agent reads before it starts.

Four roles take part. You, or the agent you talk to, are the **operator**. The **test writer**, the
**reference** and the **coder** are agents that cheeseless starts, each in a box of its own.

## Agree on a contract

The contract is two files in `acceptance/contract/`. All three agents read them, and nothing else
passes between them unasked, so what the contract leaves out nobody can know.

`spec.md` describes the program from the outside. A sentence can be tested when it names an input
and says what comes out: arguments, stdin, stdout, stderr, the exit code. Say what happens with
empty input, broken input and ties. Say what is deliberately left open, too: "the wording of the
reason is free" saves everybody a round.

`criteria.yaml` says how to start the program and what it is judged by:

```yaml
task: report                  # names the task and its branch, cheeseless/report
run: [python3, worklog.py]    # tests add their arguments to this
criteria:
  - id: totals
    description: report adds up time per project and ends with the total.
  - id: bad-line
    description: Each broken line is reported with its number, the rest are counted, exit code 1.
  - id: sum
    description: sum adds durations from stdin and prints the result.
    regression: true          # works already, and has to keep working
```

The coder will hear little more than "bad-line fails", so give each thing that can break on its own
a criterion of its own. `cheeseless contract` checks both files and lists every problem at once.

A library or a server needs a small command that exercises it, because tests can only start a
program. Each start gets a fresh copy of the project: to test something that remembers, let one start
do several things.

## Take one stage after another

`cheeseless step` starts the next agent's turn with the checks around it, and `cheeseless wait`
watches. Turns take minutes, sometimes half an hour. They run on their own, so closing the terminal
or losing the connection changes nothing.

1. **Tests.** The test writer turns the spec into tests, two or more for each criterion. The host
   then runs them on your current code and on a program that does nothing. Tests that pass there
   prove nothing, and go back.
2. **Reference.** Another agent follows the same spec without seeing a test. The tests run on its
   program twice. Where the two disagree, one of them misread the spec or the spec is unclear, and
   the test writer has to say which.
3. **Approval.** You get the number of tests for each criterion, what they were tried on, and every
   change the test writer made to the contract. You can read the tests too. `cheeseless approve`
   locks them.
4. **Code.** The coder works. When its turn ends, the tests run, and it hears which criteria fail,
   sometimes with a hint. About a third of the tests are held back: if only those fail, it is told
   just that, which usually means its program fits examples instead of the rule.
5. **Branch.** When everything passes, cheeseless creates the local branch `cheeseless/<task>` with
   two commits, the accepted tests and the program. It merges nothing and pushes nothing.

`cheeseless step --all` takes all of these without stopping in between, until it needs you.

## Questions and messages

An agent that is unsure writes a question and ends its turn. The coder and the reference ask the test
writer, and nothing is judged before the answer is there. The test writer asks you.

`cheeseless tell ROLE "..."` sends a message of your own. Use it to answer the test writer, to ask for
another test, or to point the coder to a rule. A message to the coder or the reference is checked
first: if it quotes a value that occurs only in the hidden tests, it is refused.

What concerns everybody belongs in the contract. Edit the files at any time. Each agent gets the
difference at the start of its next turn, and tests that were already approved need approval again.

## When it stops

cheeseless never fails silently and never argues for ever. It stops with a reason and says what to
do:

| It needs | Because | You |
| --- | --- | --- |
| `approval` | the tests are ready to be locked | approve them, or tell the test writer what to change |
| `answer` | the spec leaves something open that only you can decide | `tell test-writer "..."` |
| `stalled` | two roles read the spec differently and neither moves | make the spec say which one is right |
| `limit` | a role used up its turns | `step --more`, or change the contract |
| `agent` | an agent failed three times in a row | fix the login, quota or model name, or `assign` the role to another agent |
| `machine` | this computer could not do its part | `cheeseless doctor`, then `step` |

The last one is never held against anybody's work. If bubblewrap is missing or the disk is full, no
criterion fails and no agent is told that it did something wrong.

After any of these, and after a crash, a reboot or `cheeseless stop`, `cheeseless step` carries on
from where the work was. An agent's turn that outlived the host is picked up, not started twice.

`cheeseless status` says where a task stands and `cheeseless log` how it got there.
`cheeseless log --turn 5` shows what the agent did in turn 5. The test writer's turns are left out
unless you add `--hidden`.

## The next feature

Merge the branch, then write a contract with a new `task` name. The tests of the last task are part
of your repository now. Keep the old criteria and mark them `regression: true`: their tests run
again as they are, next to the new ones. Or remove a criterion, and ask the test writer to delete
its tests.

A task starts from the last commit. Work that is not committed is not part of it, and the first
reply tells you what was left out.

## Without an operator agent

`cheeseless run` does the same for a person at a terminal. It follows the work as it happens, shows
the approval and asks. With `--yes` it locks tests that pass every check by itself, which it only does
when a reference is used. Ctrl-C stops watching; `cheeseless stop` stops the work.
