# What keeps them apart

All of this depends on one thing: nobody sees what they are not supposed to see. This page says what keeps
it that way, how that is tested, and where it ends.

## Rooms

Every agent works in a box of its own, and so do the build, the tests and the program that is being tested.
A box is made with [bubblewrap](https://github.com/containers/bubblewrap), a small program that many Linux
systems use to lock applications in. A box begins empty and gets what it needs, piece by piece:

| Box | What is in it |
| --- | --- |
| test writer | your project, to read; the tests, to write |
| reference, coder | a copy of your project without any tests; the contract, to read |
| tests | the tests and the contract, but not the project |
| program | a fresh copy of the finished project for every start, but not the tests |

What is not in the list is not there: your home directory, the other boxes, the folder where the tests are
kept, other programs that are running, the network. An agent reaches the addresses of its AI model through a
door that opens for those names only.

The tests cannot start the program themselves. They hand its input to cheeseless, which starts the program
in its own box and brings back what it printed.

![The tests know the right answers. The program knows only what it is asked. Between them is a wall with two slots: input goes one way, output the other.](assets/doors.svg)

So a program cannot find a test, however hard it looks, and it cannot say anything about its own result. It
can only answer.

## What passes from one side to the other

- **The contract**, which everybody may read. When the test writer makes it clearer, the change is compared with
  the tests first, and you see it before you approve.
- **Questions and answers.** An answer that repeats something from the tests goes back to its author.
- **The verdict**: which points pass and which fail, what the author of a test wrote for this moment, and whether
  only held-back tests failed or the time was over.

Nothing else. The coder does not learn how many tests there are, what they are called or what they said.

## How this is tested

In four ways, every time somebody changes cheeseless.

**Words that exist nowhere else.** Each of these tests makes up a set of random words and hides them in the
tests of a small task: as inputs, names, comments, file names, right answers. When the task is over, every place
is searched that a coder, the reference, your own agent or the public can look at, down to the last object in
git. One word in the wrong place is a failure.

**The same task twice.** Two tasks differ in their hidden tests and in nothing else. Then everything the coder was
given is compared, byte by byte: messages, files, settings, running programs. There must be no difference at
all, because whatever could carry a hint would be one.

**Attacks from inside.** Scripted agents and programs try what a clever one would try. They search the disk, the
memory that programs share, the history of the project and the network. They fake results, swap tools, leave
messages for the next box, and try to be the test.

**Protections taken away.** A test that cannot fail proves nothing. So each protection is removed once, in a copy
of cheeseless, and the test that watches over it has to fail.

All of it runs without an AI model. To see for yourself, take a copy of the repository and run:

```sh
uv run pytest tests/isolation tests/acceptance -n 4
uv run pytest sabotage -n 4
```

## Where it ends

No lock is perfect. These are the places we know of where this one has an end.

- **Linux.** A box is as good as bubblewrap and the Linux below it. Whoever finds a mistake in them gets out, and
  has the rights of your user then. So do not run cheeseless as root. `cheeseless doctor` warns you if you do.
- **Your own agent.** The operator does not live in a box. It works with your rights, so it can open the folder with
  the tests. Its instructions say to leave it closed, and what it writes to the coder is compared with the tests. The
  same goes for windows: if your agent can look into other panes of Herdr or tmux, the test writer's pane is one of
  them.
- **The test writer.** It decides what is right, so you have to trust it as much as you trust your description. It
  cannot copy a test into an answer without being caught. It could describe one in other words.
- **The company behind the model.** Agents with the same login talk to the same account there. If the company lets
  them store files or search the web, that happens in its rooms and not in ours. If this worries you, give the test
  writer another login or another model.
- **Noticing the box.** A program can find out that it runs in one, and behave better there than at your place. Look
  for code that wants to know where it is running.
- **Appetite.** A box limits what can be seen, not how much can be used. A program can fill the disk or the memory
  until something breaks. That counts as a fault of the computer, and never as a passed test.
- **Timing.** All boxes run on one computer, and a program can measure how fast that is. Two programs that have
  agreed on a code beforehand could pass a few letters this way. The coder can also look at the clock and see how
  long the tests took. With a program that is slow on purpose it could learn how long their inputs are, and
  nothing more.

If you find another one, please [open an issue](https://github.com/kamilrybacki/cheeseless/issues).
