# Using cheeseless

This page follows one feature from the first sentence to the branch. The commands are the ones for a
shell. Over MCP they are tools with the same names, and an agent gets the short version of this page
from `cheeseless guide`.

You, or the agent you talk to, are the **operator**. The **test writer**, the **reference** and the
**coder** are agents that cheeseless starts, each in a box of its own.

## Agree on a contract

The contract is two files in `acceptance/contract/`. The three agents read them and see nothing else of
each other, so none of them can know what the contract leaves out.

`spec.md` describes the program from the outside. A sentence can be tested when it names an input and
says what comes out: arguments, stdin, stdout, stderr, exit code. Write down what happens with empty
input, with broken input and when two things tie. Write down what you leave open, too. "The wording of
the reason is free" saves everybody a round.

`criteria.yaml` says how the program is started and what it is judged by:

```yaml
task: report                  # names the task and its branch, cheeseless/report
run: [python3, worklog.py]    # the tests add their arguments to this
criteria:
  - id: totals
    description: report adds up time per project and ends with the total.
  - id: bad-line
    description: Each broken line is reported with its number, the rest are counted, exit code 1.
  - id: sum
    description: sum adds durations from stdin and prints the result.
    regression: true          # works already and has to keep working
```

The coder will hear little more than "bad-line fails". So give everything that can break on its own a
criterion of its own, and a name that says something.

`cheeseless contract` checks both files and lists all problems at once. It also says when they name a
command that no box on this machine has.

A project that has to be built gets a `build` line with the commands. If those download packages, list
the hosts under [`build_hosts`](reference.md#settings), or the first build fails.

Tests can only start a program. For a library or a server, add a small command that exercises it. Each
start gets a fresh copy of the project, so if you want to test something that remembers, let one start
do several things.

## Take one stage after another

`cheeseless step` starts the next agent's turn with the checks around it. `cheeseless wait` watches. A
turn takes minutes, sometimes half an hour, and does not depend on your terminal.

**Tests.** The test writer turns the spec into at least two tests for each criterion. The host runs
them on your current code and on a program that does nothing. A criterion whose tests all pass there
proves nothing, and goes back to the test writer.

**Reference.** Another agent follows the same spec and never sees a test. The tests run on its program
twice, so that flaky ones show. When the two disagree, somebody misread the spec, or it is unclear.
The test writer gets the failures in full and has to say which.

**Approval.** You see how many tests each criterion has, what they were tried on, and every change the
test writer made to the contract. You can read the tests as well. `cheeseless approve` locks them.

**Code.** The coder works, its turn ends, the tests run. It hears which criteria fail, sometimes with a
hint. If only held-back tests fail, it hears that, which usually means that its program fits the
examples and not the rule. If it keeps failing the same criterion, the test writer has to look at its
own tests again before anybody blames the code. Before the coder hears of a failure, the tests run a
second time, so a bad moment of your computer does not cost a turn.

**Branch.** When everything passes, there is a local branch `cheeseless/report` with two commits: the
accepted tests, then the program.

`cheeseless step --all` goes through all of this and stops where it needs you.

## Questions and messages

An agent that is unsure writes its question down and ends its turn. The coder and the reference ask the
test writer, and nothing is judged before the answer is there. The test writer asks you.

`cheeseless tell ROLE "..."` is your side of it: answer the test writer, ask for another test, point the
coder to a rule. Before a message goes to the coder or the reference it is compared with the hidden
tests, and refused if it copies an input, an expected output or the name of a test. That check misses
things, for example one word out of a longer line. So explain the rule, and make up your own example.

What everybody should know belongs in the contract. You can edit the files whenever you like. Every
agent gets the difference with its next turn, and tests you had approved need your approval again.

The test writer can make the contract clearer as well. Its version appears in your checkout, and you
see the difference at the approval. If you both changed it, yours counts, and the reply shows you what
it replaced.

## When it stops

It stops with a reason, and the reply says what to do.

| It needs | Because | You |
| --- | --- | --- |
| `approval` | the tests are ready to be locked | approve them, or tell the test writer what to change |
| `answer` | the test writer has a question only you can decide | `tell test-writer "..."` |
| `stalled` | somebody was told about a problem and changed nothing: two roles read the spec differently, a build lacks something only you can add, or files that are off limits stay changed | the reply names the problem and who can solve it; often the spec has to say who is right |
| `limit` | a role has used up its turns; failed ones do not count | `step --more`. If the contract is the reason, correct it first |
| `agent` | an agent failed three times in a row | fix its login, quota or model name, or `assign` the role to another one |
| `machine` | this computer could not do its part | `cheeseless doctor`, then `step` |

A disk that fills up during the work is `machine`. No criterion fails because of it, and no agent is
told that it made a mistake. What is missing before a step starts, such as bubblewrap, is an error of the
command itself.

After any of these, after a crash and after `cheeseless stop`, the next `cheeseless step` goes on where
the work was. If a check had failed, it runs again, so installing what was missing is all you have to
do. An agent that kept working while cheeseless was gone is waited for, not started twice.

`cheeseless status` tells where a task stands, `cheeseless log` how it got there, and
`cheeseless log --turn 5` what the agent did in turn 5. The test writer's turns are shown only with
`--hidden`, because they are about the tests.

## The next feature

The branch contains the contract, and your checkout has a copy that git does not know. Put that away
first, or git refuses to merge:

```sh
git stash push -u acceptance/contract
git merge cheeseless/report
```

Then write a contract with a new `task` name. With the old name you would reopen the finished task. The
tests of the last task are in your repository now. Keep its criteria, marked `regression: true`, and
their tests run again next to the new ones. If a criterion no longer applies, remove it: the test
writer is told that its tests have to go.

A task starts from the last commit. Changes you have not committed are not part of it, and the first
reply lists them.

Every command is about the task that `acceptance/contract` in your checkout names. If you switch to a
branch with another contract while agents are at work, they carry on, and each reply reminds you of the
task you left behind.

## Without an operator agent

`cheeseless run` does the same for a person at a terminal: it shows the work as it happens and asks you
at the approval and when the test writer has a question. `cheeseless run --yes` locks tests that pass
every check without asking. That needs a reference, because without one nobody has tried the tests on
a program that follows the spec.

Ctrl-C stops the watching. `cheeseless stop` stops the work.
