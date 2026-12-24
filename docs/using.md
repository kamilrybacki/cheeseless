# Using cheeseless

This page follows one feature from the first sentence to the branch. If you leave the commands to your
agent, you do not need them, but this is what it does. If a word is new to you, it is probably explained
in [How it works](how-it-works.md#words-you-will-meet).

The commands are for a terminal. Over MCP they are tools with the same names. Your agent gets the short
version of this page from `cheeseless guide`.

## Agree on a contract

The contract is what you want, written down. All the agents read it, and it is all they know about your
wishes. What it leaves out, none of them can know. It is two files in `acceptance/contract/`.

**`spec.md`** describes the program from the outside, in plain sentences. A sentence can be tested when it
says what goes in and what comes out:

> `report` reads lines such as `2026-12-01 blog 1h30`. A line that does not look like this is reported on
> stderr as `worklog: line N: `, followed by the reason, and the exit code is 1. The other lines are still
> counted.

Say what happens with empty input, with broken input and when two things tie. Say what you leave open,
too: "the wording of the reason is free" saves everybody a round.

**`criteria.yaml`** says how the program is started, and lists the points it is judged by:

```yaml
task: report                  # a name; the result will be the branch cheeseless/report
run: [python3, worklog.py]    # how to start the program; the tests add their arguments
criteria:
  - id: totals
    description: report adds up time per project and ends with the total.
  - id: bad-line
    description: Each broken line is reported with its number, the rest are counted, exit code 1.
  - id: sum
    description: sum adds durations from stdin and prints the result.
    regression: true          # works already and has to keep working
```

The coder will hear little more than "bad-line fails". So give everything that can go wrong on its own a
point of its own, with a name that says something.

`cheeseless contract` checks both files and lists all problems at once. It also tells you when they name a
command that the boxes do not have.

If your project has to be built first, add a `build` line with the commands. If those download
something, list the addresses under [`build_hosts`](reference.md#settings), or the first build fails.

Tests can only start a program. For a library or a server, add a small command that uses it. Each start
gets a fresh copy of your project, so if the program is supposed to remember something, let one start do
several things.

## Take one stage after another

`cheeseless step` starts the next piece of work. `cheeseless wait` watches it. An agent works for
minutes, sometimes half an hour, whether your terminal is open or not. `cheeseless step --all` goes on
until you are needed.

**Tests.** The test writer writes at least two tests for each point. cheeseless tries them on your
project as it is now and on a program that does nothing. If all tests of a new point pass there, they
prove nothing, and go back to the test writer.

**Trial.** The reference writes its own program from the same description. The tests run on it twice,
because some mistakes show only now and then. When the two disagree, the test writer sees exactly what
happened and has to say who is wrong. Then they run once more on answers that were made wrong on purpose, to
see whether they notice.

**Approval.** You see how many tests each point has and what they were tried on, the hints that a failing
test may give to the coder, and every change that was made to your description. If the tests of a point do
not look at what the program prints, it says so. You can read the tests as well. An ID such as `3f9a12c4`
stands for exactly these tests, and `cheeseless approve 3f9a12c4` locks them. If something changes before
you do, the old ID no longer works and you see the new state.

**Program.** The coder works, and after each attempt the tests run. It hears which points fail, sometimes
with a hint. If it keeps failing the same one, the test writer has to look at its own tests again before
anybody blames the program. And before the coder hears of a failure, the tests run a second time, so a bad
moment of your computer does not cost it an attempt.

**Branch.** When everything passes, there is a branch `cheeseless/report` on your computer, with two
commits: first the tests you approved, then the program.

## Questions and messages

The coder and the reference ask the test writer, and nothing is judged before they have an answer. The
test writer asks you.

You can write to each of them with `cheeseless tell ROLE "..."`, for example `cheeseless tell
test-writer "Please test very long lines, too."` Before a message goes to the coder or the reference, it
is compared with the hidden tests, and refused if it copies something from them. That check misses
things, for example an ordinary word without quotes, or a value in other words. So explain the rule, and
make up your own example.

What everybody should know belongs in the contract. You can edit its files whenever you like. Every agent
gets to see what changed before its next turn, and tests you had approved need your approval again.

The test writer can make the contract clearer as well. Its version appears in your files, and you see the
difference at the approval. If you both changed it, yours counts, and the reply shows you what it
replaced.

## When it stops

It stops with a reason, and the reply says what to do.

| It needs | Because | You |
| --- | --- | --- |
| `approval` | the tests are ready | approve them, or tell the test writer what to change |
| `answer` | the test writer has a question that only you can decide | answer with `tell test-writer "..."` |
| `stalled` | somebody was told about a problem and changed nothing. Two of them may read the description differently, or the project cannot be built without something that only you can add | read the reply: it names the problem and who can solve it. Often the description has to say who is right |
| `limit` | an agent has used up its attempts | `step --more`. If the contract is the reason, correct it first |
| `agent` | an agent failed to work three times in a row | look at its login, its quota and the name of its model, or `assign` the role to another agent |
| `machine` | this computer could not do its part | `cheeseless doctor`, then `step` |

A disk that fills up is `machine`. No point fails because of it, and no agent is told that it made a
mistake.

After any of these, after a crash and after `cheeseless stop`, the next `cheeseless step` goes on where
the work was. If a check had failed, it runs again, so it is enough to put right what was wrong. An
agent that kept working while cheeseless was gone is waited for, not started twice.

`cheeseless status` tells you where a task stands, `cheeseless log` how it got there, and
`cheeseless log --turn 5` what the agent did in turn 5. The test writer's turns are shown only with
`--hidden`, because they are about the tests.

## The next feature

The branch contains the contract, and your folder has a copy that git does not know. Put that away first,
or git refuses to merge:

```sh
git stash push -u acceptance/contract
git merge cheeseless/report
```

Then write a contract with a new `task` name. With the old name you would open the finished task again.
The tests of the last task are in your project now. Keep its points and mark them `regression: true`,
and their tests run again next to the new ones. If a point no longer applies, remove it: the test writer
is told that its tests have to go.

A task starts from your last commit. Changes you have not committed are not part of it, and the first
reply lists them.

Every command is about the task that `acceptance/contract` in your folder names. If you switch to a branch
with another contract while agents are at work, they carry on, and each reply reminds you of the task you
left behind.

## Without an agent to talk to

`cheeseless run` does the same for a person at a terminal. It shows the work as it happens, and asks you
at the approval and when the test writer has a question. `cheeseless run --yes` approves tests that pass
every check without asking. That needs a reference, because without one nobody has tried the tests on a
program that follows the description.

Ctrl-C stops the watching. `cheeseless stop` stops the work.
