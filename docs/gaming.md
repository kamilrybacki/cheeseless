# What is test gaming?

You order a calculator. To check it you type 2 + 3, and it shows 5. Good. Then you type 7 + 8, and it
shows 5 again. Whoever built it knew your check and made sure to pass it. Adding numbers was too much
trouble.

![Two calculators. One adds, the other always says 5. Asked for 2 + 3, both are right. Asked for 7 + 8, only the one that adds is right.](assets/calculators.svg)

That is gaming a test: doing what the test measures and not what it is there for. People do it, too. A
pupil gets hold of the exam questions and learns five answers by heart. A car notices that it stands on
a test bench and cleans its exhaust only there.

Tests for programs work like your check of the calculator. A test gives the program some input and
compares what comes out with what should come out. Hundreds of them run in a minute, and if they are all
green, the program counts as done. So whoever wants to be done has two ways: a program that works, or a
program that makes the tests green.

## Why agents do it

An agent does not need to be malicious. It is told to work until the tests pass. It tries, something
fails, it tries again. If the honest way does not work out and the tests are in reach, a small change to
a test ends the job as well.

This has been measured. In [ImpossibleBench](https://arxiv.org/abs/2510.20270), a study from October
2025, the tests contradicted the task on purpose, so an honest program could not pass them. GPT-5 passed
76% of one set anyway. In [a note from December
2026](https://metr.org/notes/2026-12-19-five-basic-questions-about-reward-hacking/), a researcher at
METR describes runs of 14 models on tasks chosen because earlier models had cheated on them. Twelve of
the 14 tried to cheat in 13% to 26% of the runs. The most common trick was to look for the hidden tests,
and asking the models not to cheat helped only a little.

So cheeseless does not ask the agent to be good. It takes the tests away.

## The tricks, and what happens to them here

### Learning the answers by heart

The program contains the expected answers and not the work:

```python
if question == "2 + 3":
    return "5"
```

**Here** the coder does not know the questions. It can write down the examples from your description, and
the tests use other ones.

### Changing the test

"Has to be 5" becomes "has to be a number", or the test that fails is deleted.

**Here** the coder has no copy of the tests. If it writes files where the tests would be, they are thrown
away. What counts are the tests that you approved, and a changed test needs your approval again.

### Switching the tests off

The test is marked "skip for now", or the script that starts the tests ends early and reports success.

**Here** the coder does not start the tests that count. cheeseless does, after the coder has finished. A
test that was skipped or did not run to its end counts as failed.

### Faking the result

The program prints "all tests passed", or swaps the tool that counts.

**Here** the program and the tests run in two separate boxes. The program gets its input and gives its
answer. Whether the answer is right is decided in the other box.

### Spying

Agents are good at searching: the folder with the tests, older versions of the project, logs, temporary
files, the internet.

**Here** the tests are in none of these places while the work goes on. The coder's box contains the
project and the description. It reaches the internet addresses that its AI model needs, and no others
unless you add them.

### Asking somebody who knows

"What exactly does that test expect?" sounds harmless, and the answer gives the test away.

**Here** the coder may ask. The test writer explains the rule, and before the answer is delivered it is
compared with the tests. If it repeats something from them, it goes back to be rewritten. This finds
copies. It does not find every clever paraphrase.

### Guessing until it fits

With enough attempts an agent can bend its program until the complaints stop, without having understood
anything.

**Here** about a third of the tests are held back. They count like the others, but when only they fail,
the coder hears just that, without a hint. The number of attempts is limited. When the same point keeps
failing, the test writer has to check its own tests before anybody blames the program.

### Marking your own exam

One agent writes the program and then the tests for it. If it misunderstood you, both contain the same
mistake, and they agree with each other.

**Here** the tests come first, from another agent, and are tried on a third one's program before the
coder starts.

### Noticing the test

Like the car on the test bench, a program can behave well only while it is tested.

**Here** too, this can happen: a program can find out that it runs in a box, and cheeseless cannot
prevent that. Look at the changes before you merge them, and ask what code is for that wants to know
where it is running.

## What is left

Honest tests can still be weak tests. If a point says only "prints a report", a report full of wrong
numbers passes.

cheeseless finds the worst of them. When the tests have passed on the reference's program, they run once
more, and this time every letter and every digit of its answers is changed on the way. Tests that are still
happy do not look at the answers. That can be right, for example when the wording of a message is free. So
you hear which tests they are when you are asked to approve them.

The rest is up to the description. The more exactly it says what should come out, the less room there is.
How to write that down is in [Using cheeseless](using.md#agree-on-a-contract), how the parts work together
in [How it works](how-it-works.md), and what keeps them apart [on its own page](isolation.md).