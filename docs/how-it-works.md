# How it works

Four names are enough to follow a task:

- The **operator** is the agent you talk to. It writes the description with you, starts the others, and
  asks you when something is unclear. You can also do this yourself.
- The **test writer** is an agent that turns every point of the description into tests.
- The **reference** is an agent that writes a throwaway program from the description. The tests are
  tried on it, to find mistakes before they cost anything.
- The **coder** is the agent that writes the program you get.

The last three work one after another, each in a **box**: a closed room on your computer. An agent in a
box sees the files it was given and nothing else, not your home folder, not the other boxes. The agents
cannot talk to each other. cheeseless carries their messages, and checks them first.

## Who sees what

![Test writer, reference and coder all see what you asked for and your project so far. Only the test writer sees the hidden tests, and only the coder sees the new program.](assets/views.svg)

The test writer does not see how a program is written. When a test fails, it sees what the program was
given and what it answered, because it has to find out whether the test is right.

The operator is told to leave the tests alone, unless you ask it to look. What it does not know, it
cannot let slip.

## What the coder hears

<!-- the site shows views.html here -->
A test, as the test writer sees it:

```python
@pytest.mark.criterion("bad-line")
@pytest.mark.tell("It crashes on a broken line.", when=lambda r: "Traceback" in r.stderr)
@pytest.mark.tell("A line with a missing field is broken, too.")
def test_missing_duration(candidate):
    result = candidate.run(["report"], stdin="2026-12-01 blog\n")
    assert result.returncode == 1
    assert result.stderr.startswith("worklog: line 1: ")
```

What the coder is told when its program fails it:

```
1 of 2 criteria pass.

FAIL  bad-line: Each broken line is reported with its number,
      the rest are counted, exit code 1.
      hint: A line with a missing field is broken, too.
ok    totals
```
<!-- until here -->

The sentence after `bad-line` comes from your description, so the coder knew it before. The hint was
written by the test writer for this moment. A test can have several of them, and each one says when it
fits. Here the first is for a crash, and the second for everything else.

A hint explains the rule that is broken and never names the values. cheeseless compares all hints with the
tests before anything runs, and shows them to you before you approve.

About a third of the tests give no hint at all. They are **held back**:

![Six tests out of nine: when one fails, the coder hears which point, and a hint. Three out of nine: when one fails, the coder hears only which point.](assets/held-back.svg)

Think of the first kind as practice papers and of the second as the final exam. If only held-back tests
fail, the program probably fits the cases the coder thought of and not the rule in your description, and
the coder is told so. Which tests are held back is drawn at random after you have approved them.

## Why there is a second program

A test can be wrong, too. Perhaps it asks for something you never wanted, or your description can be
read in two ways and the test writer took one of them without noticing.

A coder that runs into such a test would lose its attempts on it. So the reference goes first. It writes
the same program from the same description, only to be tested. Every disagreement between its program and
the tests goes back to the test writer, which has to say what is wrong: the test, the description, or
the program. The other agents never see the throwaway program, and it never becomes part of your project.

## When something is unclear

Agents may ask. The coder and the reference write their question down and stop working. The test writer
answers, or makes the description clearer, and only then the work goes on. What the test writer cannot
decide, it asks you. You see every change to the description before you approve the tests.

## When something breaks

A full disk, a lost connection or an expired login is not the fault of the program, and no agent is told
that it made a mistake. The work stops and tells you what is missing. Once that is fixed, `cheeseless
step` goes on from there.

Agents can also run in circles. So everything has a limit: how many attempts each of them has, how long
one may take, how long the tests may run. When a limit is reached, you are asked.

## A whole task

This is the log of a trial run, with a language model in every role. The job was a `report` command for a
small script that adds up working hours.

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

Look at 18:51. The reference had found four places where the description could be read in two ways, and it
asked. If nobody had asked, the coder would have guessed.

## Words you will meet

- **Agent**: a program that uses an AI model to work on its own, for example Claude Code or Codex.
- **Spec**: the description of what the program has to do, in the file `spec.md`.
- **Criterion** (plural: criteria): one point of it that can pass or fail by itself, such as `bad-line`.
- **Contract**: the spec and the list of criteria together. All agents read it.
- **Test**: a small check. It starts the program with some input and compares the answer.
- **Hidden test**: a test that the reference and the coder do not get to see.
- **Turn**: one stretch of work of one agent. It gets its messages, works, and stops.
- **Host**: the part of cheeseless that runs on your computer, outside the boxes. It starts the agents
  and runs the tests.
- **Branch**: a version of your project in git, next to the one you have. **Merging** it means taking
  its changes over.

The next page, [Using cheeseless](using.md), goes through a task command by command. How it is built is
described in [Inside cheeseless](architecture.md).