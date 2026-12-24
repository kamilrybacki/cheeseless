---
name: cheeseless-contract
description: >-
  Turns a wish into the contract of a cheeseless task: spec.md and criteria.yaml. Use before a task
  starts, when the user has only a rough idea of it, when a criterion is vague or cannot be tested from
  outside, when a task has stalled because the spec can be read in two ways, or when a library, an HTTP
  service, a bug fix or a refactoring has to be made testable through one command. In Polish, for
  example: "zrób z tego kontrakt", "o co jeszcze trzeba dopytać, zanim cheeseless ruszy?", "jak to
  sprawdzić z zewnątrz?". Not for tickets, user stories or documentation that no cheeseless task is
  judged by.
license: Apache-2.0
---

# Write the contract of a cheeseless task

This is for the operator, the agent that the user talks to. `cheeseless guide` says what the two files are
for and shows their format. Read it first. This page is about what goes into them.

Somebody writes a test from your spec and somebody else a program, and they never talk. So put one
question to every sentence: for the same input, would both write down the same output? If not, say which
one is right, or say that it is open.

## 1. Look before you ask

Start the program as it is now, with ordinary, empty and broken input. Which exit codes does it use, how
do its messages begin, how does it print numbers? New behaviour should go on like that, and you need not
ask the user about it.

## 2. Find a way in for the tests

A test can do one thing: start the program with arguments and stdin, then look at stdout, stderr and the
exit code. It brings no files and has no network. Each start begins with a fresh copy of the project and
knows nothing of the last one.

| You have | Let the spec say |
| --- | --- |
| a library | a small command reads arguments or stdin, calls the function and prints what it returns |
| an HTTP service | a small command starts it on a free port, sends it the requests from stdin, prints the answers and stops it |
| something that remembers | one start takes several commands, one on each line of stdin |
| input from files | `-` stands for stdin, or the tests use sample files that are in the last commit |
| output to files | they are printed when it is done, each after its name; binary ones in hex or as a checksum |
| today's date, random numbers | an option sets them, such as `--now 2026-12-24T12:00:00Z` or `--seed 7` |
| another service | an option or a variable in `env` makes it read a recorded answer from the project |
| questions or colours at a terminal | options give the answers and switch colours on, such as `--yes` and `--color always`; there is no terminal |
| a refactoring | all it does today, marked `regression: true`, and one thing that a command can show to be new, such as an import that is gone or the length of the longest file |
| speed | a generous number: "a million lines on stdin take less than 20 seconds" |

Three rules for such a small command:

- It passes things on and has no rules of its own, and the spec says so. Otherwise the coder may build the
  feature into the command, and the library still lacks it.
- A criterion marked `regression: true` is tried on the last commit before anybody works. So the command
  it goes through has to be in that commit. This is the one piece of code you write yourself: before the
  task starts, shown to the user, and committed with their consent.
- If nothing is marked, the coder can write the command as part of the job. Describe it like the rest.

A contract in which everything is marked `regression: true` is fulfilled by a project that nobody has
touched. That is why a refactoring needs one criterion of another kind.

Two complete contracts, from the wish to both files:

- [references/library-bug-fix.md](references/library-bug-fix.md): a bug in a function, what must not
  change around it, and a command that was committed first. Read it for anything that is not a program.
- [references/http-service.md](references/http-service.md): a new service that remembers things. Read it
  for servers, and for everything that takes several steps to test.

## 3. Ask about the edges

Go through this list for each input and each output, and keep what the project does not answer:

- **nothing**: no arguments, empty stdin, a blank line, a table with only its header
- **broken**: a missing field, a word where a number belongs, an unknown option. What happens to the rest?
- **twice**: the same key, the same option, the same request again
- **the ends**: zero, negative, very long, very many
- **a tie**: what comes first when two things are equal?
- **characters**: spaces around a value, tabs, Windows line ends, letters outside ASCII, upper and lower case
- **the output**: order, decimal places and how they are rounded, the last line end, what goes to stderr,
  the exit code of each case, whether anything is printed before an error

Put the questions that change what the user gets into one message, each with your proposal: "A line
without a duration: I would report it on stderr, count the others and end with exit code 1. Is that
right?" A proposal can be answered with yes. Settle the small things yourself, and list them when you
show the contract.

## 4. Write it down

- **Exact where a test compares.** Give an input with its output, character for character. "Sorted by
  duration" leaves ties open; "longest first, equal ones in alphabetical order" does not.
- **Open where it does not matter.** "The message is free, but it goes to stderr and names the line." What
  the spec calls open is not tested, so nobody argues about it.
- **What, not how.** No test sees a class or a file name. If the user cares how it is built, put that into a
  section of its own for the coder, and look at it yourself in the review.
- **Few examples.** The coder reads them, so the test writer has to use others. One for each rule is enough.
- **In the language of the project**, even if you talk with the user in another one.

## 5. Cut it into criteria

One for each thing that can break while the rest works. Mark what works today and could suffer from the
change, and try it on the program first: a marked criterion that fails today is sent back. If there are more
than ten, make two tasks of it, one after the other. The second one keeps the criteria of the first, marked.

These are not criteria, and this is what they could become:

| Vague | Testable |
| --- | --- |
| Broken lines are handled gracefully. | Each broken line is reported on stderr with its number, the others are counted, exit code 1. |
| Prints the average. | Prints the average with two decimal places, halves rounded up, and `n/a` when there are no values. |
| Nothing else changes. | One criterion with `regression: true` for each thing that somebody relies on. |
| The code is clean. | Leave it out. That is for the review. |

## 6. Check it twice

`cheeseless contract` finds what a parser can find: missing keys, bad names, a tool that no box has. It
cannot tell whether a sentence is clear. So take each criterion, make up one input, and work out the exact
output from the spec alone. Where you have to guess, the spec is not finished.

Then show the user both files, what you left open and what you settled yourself. Look at `git status` too:
the agents get the last commit, and nothing else of the project.

## When a task has stalled at the spec

The reply names the criteria. Read what the spec says about them and look for the second reading; the
question that a role asked often points to it. Ask the user if it changes what they get. The test writer
may have edited the files in `acceptance/contract`, so read them again before you do. Then run
`cheeseless contract` and `cheeseless step`: every role gets the difference.
