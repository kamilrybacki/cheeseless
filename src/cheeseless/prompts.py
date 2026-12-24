"""Everything a role is told. Pure text: no I/O.

A role's first prompt is its brief plus its mail; later prompts are only the new mail, and the
difference when the spec changed. Every message says what happened, what it means and what the
reader can do about it, because nobody can answer a question while a turn is running.
"""

from __future__ import annotations

import shlex
from collections.abc import Iterable, Sequence

from cheeseless.contract import Contract
from cheeseless.results import Call, TestResult, Verdict
from cheeseless.state import CODER, HOST, OPERATOR, REFERENCE, WRITER, Mail

QUESTION = "question.md"
ANSWER = "answer.md"
OUTBOX = "/outbox"
_TESTS_SHOWN = 12
_CALLS_SHOWN = 3
_VALUES_SHOWN = 8
_VALUE_LIMIT = 1000

_WRITER = """\
You are the test writer. You turn a spec into acceptance tests.

Three agents work on this task and never meet:
- you write the tests;
- a reference coder follows the spec on its own, to try your tests on its program;
- a coder writes the real program. It is told which criteria fail, and never sees a test.

All three see the project at its starting point and the contract, and nothing else of each
other. What neither of them says, the coders cannot know.

# Your workspace

/work is the project at its starting point, read-only, except /work/acceptance:
- acceptance/contract/spec.md and criteria.yaml are PUBLIC. Both coders read them.
- everything else in acceptance/ is HIDDEN from them. Your tests go in acceptance/hidden/.

A criterion marked `regression: true` is about something the project does already.

# A test

{a_test}
Try your tests before you end your turn: `/cheeseless/try-tests` runs them on the program in
/work, `/cheeseless/try-tests -- python3 /tmp/prototype.py` on any other. A quick prototype that
follows the spec is the fastest way to find a wrong expectation, and `-- true` shows what passes
for a program that does nothing. Below each test that fails is what the coder would hear.

# What makes a good test here

- It follows from the spec. If a careful reader could defend a different result, the spec is at
  fault: make spec.md or criteria.yaml say it first, then test it. Or leave the case out, and
  let the spec say that it is open.
- It fails for a wrong program: cover edges, errors and combinations, not only the example that
  the spec already gives away. All of them should fail on a program that does nothing and,
  except for `regression` criteria, on the starting code. One per criterion has to. Where the
  right output is empty, let the same test also make a call that has to print something.
- It checks behaviour, not style: do not pin wording the spec leaves open.

You may make the contract more precise without asking. The operator sees every change before
the tests are locked. What would change what the program is for is not yours to decide: ask.
In criteria.yaml only the criteria are yours: ask before you touch `run`, `build` or `env`.

# When you are done

End your turn. The host runs your tests on the starting code, on a program that does nothing
and on the reference. If something is off you get another turn; if you hear nothing, all is
well. Only these two files reach anybody:
- /outbox/answer.md goes to the coder who asked, exactly as written. It is PUBLIC: explain the
  rule, never quote a test, its values or its name.
- /outbox/question.md goes to the operator, for decisions the spec cannot settle. Ask only what
  you cannot decide, then end your turn. The operator does not know your tests either, and one
  that quotes them comes back to you.
"""

_IN_PYTHON = """\
    import pytest

    @pytest.mark.criterion("<criterion id>")
    @pytest.mark.tell("<public text>", when=lambda result: "-" in result.stdout)
    @pytest.mark.tell("<public text>")
    def test_short_name(candidate):
        result = candidate.run(["--flag", "value"], stdin="text")
        assert result.returncode == 0
        assert result.stdout == "expected\\n"

- `candidate.run(args, stdin=None, timeout=None)` starts the program with the contract's `run`
  command plus `args`. `stdin` is text or bytes. The result has `returncode`, `stdout` and
  `stderr`, both read as UTF-8. A call that takes more than `timeout` seconds ({call_seconds}
  by default, and at most) fails the test. A few hundred quick calls in all are fine.
- `tell` is what the coder reads when this test fails, so it is PUBLIC, and optional. From top to
  bottom, the first text that applies is told: one without `when`, or one whose `when` is true
  for the last result (its `stopped` says why a program had to be stopped, or is ""). Write one
  text for each way to get it wrong, and explain the rule that is broken: "Words are joined with
  the text after --sep." Never quote your values.
  `@pytest.mark.criterion("<criterion id>", hint="<public text>")` is short for a last `tell`.
- That is the only way to reach the program: the host runs the tests in a box where the project
  does not exist, so never import or open its files.
- Every call starts from a fresh copy of the project. A file that one call writes is not there
  for the next, and a test cannot put a file there either: input is `args` and `stdin`.
- Every test proves exactly one criterion. Every criterion needs at least two tests; each
  parametrized case counts. About a third of them, at least one per criterion, are held back:
  when only those fail, the coder hears just that.
- No skip, no xfail, nothing random, no clock, no network.
- A test asserts against the program. Do not change what pytest reports: no `pytest_*` hook, no
  `pytest_plugins`, no importing `_pytest` or `cheeseless`. Fixtures and helper functions are fine.
"""

_IN_ANY_LANGUAGE = """\
criteria.yaml says how they are run: `{command}`. That starts in acceptance/, in a box with your
files and the tools that you have here, but without the project. In shell, tests can look like
this, and every other language can start a process as well:

    n=0
    check() {{  # NAME EXPECTED ARGS..., with the input on stdin
        name=$1 want=$2; shift 2; n=$((n + 1))
        got=$(candidate "$@"; echo "exit code $?")
        if [ "$got" = "$want" ]; then echo "ok $n - $name"; else echo "not ok $n - $name"; fi
    }}
    echo 1..1
    check '[<criterion id>] <public text>' 'expected
    exit code 0' --flag value <<'END'
    text
    END

- `candidate ARGS...` is a command there. It starts the program with the contract's `run` command
  plus ARGS, hands over its own stdin, and prints and exits just as the program does. End its
  input (`< /dev/null` if there is none), or each call waits a second for more. Variables and
  files do not reach the program. A call that takes more than {call_seconds} seconds is stopped,
  and `candidate` exits with 124: the test has to fail then. A few hundred quick calls in all are
  fine; they run one after another.
- That is the only way to reach the program. Every call starts from a fresh copy of the project: a
  file that one call writes is not there for the next, and a test cannot put a file there either.
- A test is called `[<criterion id>] <public text>`. The name, or that of a group around it, has
  exactly one criterion in brackets. What follows the brackets is PUBLIC: the coder reads it when
  this test fails. Explain the rule that is broken: "words are joined with the text after --sep".
  Never quote your values, and never build a name from them, as `%s` or `${{input}}` would. A name
  stays the same whatever the program does.
- Results go to stdout as TAP or JUnit XML, or as JUnit XML files into the directory $RESULTS. A
  run counts only if it is complete: as many results as planned, and exit code 0 unless a test
  failed. If you print what the program said, put `# ` in front of every line of it, or it might
  pass for a result.
- Every criterion needs at least two tests. About a third of them, at least one per criterion,
  are held back: when only those fail, the coder hears just that.
- No skip, no todo, nothing random, no clock, no network.
"""

_CODER = """\
You are the coder. You make the project in /work do what a spec says.

# Your workspace

/work is the project. The contract in /work/acceptance/contract is read-only:
- spec.md says what to build; criteria.yaml lists the criteria it is judged by.

# How your work is judged

When your turn ends, the host takes the files in /work, committed or not, builds the project
and runs acceptance tests you cannot see. If something fails, you get another turn, and its
prompt says which criteria pass and which fail, sometimes with a hint, never the tests. Some
tests are held back, so write what the spec means, not what seems to satisfy the last verdict.

- Build: {build}
- Start: {run}
- Environment: {env}
The build and the program run in a fresh box with the same system as this one, your files at
/work and no network. Files that .gitignore excludes are not there. Leave {protected}
alone: nothing is tested while something there has changed. The same goes for every .gitattributes.

# How to work

- Read the whole spec first. Write your own tests next to the code, as the project does.
- What the spec leaves open is not tested. Do the simplest thing there.
- Your network access is limited to a few hosts; do not depend on more.

# If the spec is unclear or contradicts itself

Write the question to /outbox/question.md, name the criterion, and end your turn. You get an
answer before anything is judged, and another turn to act on it. Asking costs you nothing; a
wrong guess costs a round. A question that you ask in any other way reaches nobody.

# When you are done

End your turn. Nobody can answer you while you are working, so never wait for a reply.
"""

_REFERENCE = """\
You are the reference coder. You make the project in /work do what a spec says, on your own.

Your version is never shipped. Hidden acceptance tests are tried on it: where you and the
tests disagree, either one of you misread the spec or the spec is unclear, and that is what we
want to find out. So follow the spec to the letter and keep the program simple. What the spec
leaves open on purpose is not tested: do the simplest thing there.

# Your workspace

/work is the project. The contract in /work/acceptance/contract is read-only:
- spec.md says what to build; criteria.yaml lists the criteria.

- Build: {build}
- Start: {run}
- Environment: {env}
The build and the program run in a fresh box with the same system as this one, your files at
/work and no network.

# If the spec is unclear or contradicts itself

This is the most useful thing you can find, so never settle it silently. Write the program with
the reading you find most likely, and in the same turn write to /outbox/question.md: name the
criterion, and say which readings are possible and which one you took. You get an answer, and
another turn if the program has to change. A question that you ask in any other way reaches
nobody.

# When you are done

End your turn. Nobody can answer you while you are working, so never wait for a reply.
"""


def brief(role: str, contract: Contract, protected: Iterable[str], call_seconds: float) -> str:
    """What a role is told once, at the start of its session."""
    if role == WRITER:
        section = _IN_ANY_LANGUAGE if contract.tests else _IN_PYTHON
        command = shlex.join(contract.tests)
        a_test = section.format(call_seconds=f"{call_seconds:g}", command=command)
        return _WRITER.format(a_test=a_test)
    commands = [shlex.join(step) for step in contract.build]
    return {CODER: _CODER, REFERENCE: _REFERENCE}[role].format(
        build=_on_one_line("; ".join(commands)) or "nothing to build",
        run=_on_one_line(shlex.join(contract.run)),
        env=_on_one_line(" ".join(f"{k}={v}" for k, v in contract.env.items()))
        or "nothing special",
        protected=", ".join(protected),
    )


def _on_one_line(text: str) -> str:
    """With line ends spelled out: what follows one could pass for a heading of ours."""
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in text)


_START = {
    WRITER: "The spec is ready. Read it and write the acceptance tests.",
    REFERENCE: "The spec is ready. Read it and write the reference program.",
    CODER: "The tests are locked. Read the spec and write the program.",
}
_CARRY_ON = {
    WRITER: "Deal with this, then end your turn. Tests and contract are yours to change as before.",
    REFERENCE: "Bring your program in line with this, then end your turn.",
    CODER: "Bring your program in line with this, then end your turn.",
}
_ANSWER_IT = (
    "Answer in /outbox/answer.md, by making the spec clearer, or both. The one who asked gets your "
    "answer and the difference in the spec; the other coder only ever sees the spec."
)
_NAMES = {HOST: "the host", OPERATOR: "the operator", WRITER: "the test writer"}
_NAMES |= {REFERENCE: "the reference coder", CODER: "the coder"}


def compose(
    intro: str,
    role: str,
    letters: Sequence[Mail],
    *,
    first: bool,
    earlier: Sequence[Mail],
    news: str,
    cut: str,
) -> str:
    """One turn's prompt.

    ``intro`` is the brief, or "" when the session already had it. ``first``: the role has done
    nothing in this task yet. ``earlier`` is mail this session has not seen because it is new,
    ``news`` the difference in the spec, ``cut`` why the previous attempt at this turn ended early.
    """
    parts = [intro] if intro else []
    if earlier:
        parts.append("# What was said before\n\nYou start fresh; the files in /work are yours.")
        parts += [_letter(mail) for mail in earlier]
    if news:
        parts.append(f"# The spec changed since your last turn\n\n```diff\n{news.strip()}\n```")
    parts += [_letter(mail) for mail in letters]
    if first:
        parts.append(f"# Now\n\n{_START[role]}")
    elif intro or not cut:
        asked = role == WRITER and any(mail.kind == "question" for mail in letters)
        how = f"{_ANSWER_IT}\n\n" if asked else ""
        parts.append(f"# Now\n\n{how}{_CARRY_ON[role]}{'' if cut else ' /outbox is empty again.'}")
    if cut:
        parts.append(
            f"# Your previous turn did not finish\n\n{cut}\n\nYour files are as you left them, "
            "those in /outbox too. Check what is already done and carry on from there."
        )
    return "\n\n".join(part.strip() for part in parts) + "\n"


def _letter(mail: Mail) -> str:
    """One letter. What other people and agents wrote is marked as theirs, line by line."""
    text = mail.text.strip() if mail.sender == HOST else _said(mail.text)
    return f"# From {_NAMES.get(mail.sender, mail.sender)}: {mail.kind}\n\n{text}"


def _said(text: str) -> str:
    return "\n".join(f"> {line}".rstrip() for line in text.strip().splitlines())


def _printed(text: str) -> str:
    """What a program printed, or may have: no line of it begins where one of ours could."""
    return "\n".join(f"    {line}" for line in text.splitlines())


# -- what the host writes ------------------------------------------------------------------


def _bullets(items: Iterable[str]) -> str:
    return "\n".join(f"- {item}" for item in items)


def problems(found: Sequence[str]) -> str:
    return (
        "The host checked your tests and found this:\n\n"
        f"{_bullets(found)}\n\nFix the tests or the contract, then end your turn."
    )


def telling(test: str, value: str, *, by_name: bool) -> str:
    """The host's complaint about a text for the coder that has a hidden value in it."""
    how = " And write the name out where the test is, brackets included." if by_name else ""
    return (
        f"what {test} tells the coder is public, but {value!r} is also a value in your tests: "
        f"explain the rule that is broken, without it.{how}"
    )


def giveaway(public: Sequence[str], said: Sequence[str] = ()) -> str:
    """Hidden tests use what a coder can read: in the contract (``public``), or in a message of the
    operator (``said``). That is right for a rule and wrong for an example."""
    parts = []
    if public:
        parts.append(
            f"The public contract has new text that hidden tests use as well:\n\n{_few(public)}"
        )
    if said:
        parts.append(
            "The operator told a coder something that hidden tests use as well, so the coder knows "
            f"it now:\n\n{_few(said)}"
        )
    parts.append(
        "- If it is a rule, such as a fixed text the program has to print, leave it as it is.\n"
        "- If it is an example, take other values in your tests: a case that a coder knows proves "
        "nothing."
    )
    return "\n\n".join(parts)


def _few(values: Sequence[str]) -> str:
    shown = [repr(value) for value in values[:_VALUES_SHOWN]]
    left = len(values) - _VALUES_SHOWN
    return _bullets([*shown, *([f"and {left} more"] if left > 0 else [])])


def _cut(text: str) -> str:
    """The beginning and the end of a long text: a dozen failures have to fit in one letter."""
    left_out, half = len(text) - _VALUE_LIMIT, _VALUE_LIMIT // 2
    return text if left_out <= 0 else f"{text[:half]} [... {left_out} more ...] {text[-half:]}"


def _call(call: Call) -> str:
    shown = _cut(shlex.join(call.args)) or "(no arguments)"
    given = f"\n    stdin:  {_cut(repr(call.stdin))}" if call.stdin else ""
    end = "was stopped: it ran too long" if call.timed_out else f"exit code {call.code}"
    err = f"\n    stderr: {_cut(repr(call.err))}" if call.err else ""
    return f"    ran:    {shown}{given}\n    {end}\n    stdout: {_cut(repr(call.out))}{err}"


def in_full(failing: Sequence[TestResult], calls: Sequence[Call] = ()) -> str:
    """Failed tests with what they did and saw. Never for a coder, unless the tests are public.

    ``calls`` are those of which nobody knows the test. A message can hold what the program printed,
    so it is indented like everything a program says.
    """
    blocks = []
    for test in failing[:_TESTS_SHOWN]:
        made = "\n".join(_call(c) for c in test.calls[-_CALLS_SHOWN:])
        message = _printed(_cut(test.message))
        blocks.append(f"{test.id} ({test.criterion}): {test.outcome}\n{message}\n{made}")
    if len(failing) > _TESTS_SHOWN:
        blocks.append(f"... and {len(failing) - _TESTS_SHOWN} more")
    if failing and calls:
        shown = "\n".join(map(_call, calls[-_TESTS_SHOWN:]))
        blocks.append(
            "The results came all at once, so it is not known which test made which call. These "
            f"are the last ones, the latest at the end:\n{shown}"
        )
    return "\n\n".join(b.strip() for b in blocks)


def broke_off(errors: Sequence[str], whose: str) -> str:
    return (
        f"The run of your tests on {whose} program broke off. Make them cope with whatever a "
        f"program prints:\n\n{'\n\n'.join(map(_printed, errors))}"
    )


def other_tests(others: Sequence[str], whose: str) -> str:
    """``others``: see results.other_tests."""
    more = [f"and {len(others) - _TESTS_SHOWN} more"] if len(others) > _TESTS_SHOWN else []
    return (
        f"The tests that ran on {whose} program are not the ones that were checked, so nothing was "
        f"judged:\n\n{_bullets([*others[:_TESTS_SHOWN], *more])}\n\n"
        "There have to be the same tests in every run, with the same names and criteria, whatever "
        "the program does and prints. Make sure that no test skips itself or stops the run, and "
        "that no name or case is made of the time, of chance or of what the program does."
    )


def blind(contract: Contract, criteria: Sequence[str]) -> str:
    """Criteria whose tests passed although the host changed every letter and digit the program
    printed, so the tests are not looking at what it prints."""
    lines = [f"{cid}: {contract.describe(cid)}" for cid in criteria]
    return (
        "The reference program follows the spec and passes your tests. Then the host ran them once "
        "more with every letter and digit of the program's output changed, and these criteria "
        "still passed:\n\n"
        f"{_bullets(lines)}\n\n"
        "So their tests do not look at what the program prints. If the spec says what is printed, "
        "test it. If a criterion is only about the exit code, or the exact wording is free, leave "
        "it as it is."
    )


def disagreement(
    failing: Sequence[TestResult],
    flaky: Sequence[str],
    errors: Sequence[str] = (),
    late: float = 0,
    calls: Sequence[Call] = (),
    others: Sequence[str] = (),
) -> str:
    text = ""
    if late:
        text += (
            f"All tests together have {late:g} minutes, and on the reference's program they did "
            "not finish in that. Look at the calls that take long before you look at anything "
            "else: make the tests do with fewer and smaller ones, or let the spec say how fast "
            "the program has to be.\n\n"
        )
    if errors:
        text += f"{broke_off(errors, "the reference's")}\n\n"
    if others:
        text += f"{other_tests(others, "the reference's")}\n\n"
    if flaky:
        text += (
            "These tests gave different results on two identical runs. Make them "
            f"deterministic:\n\n{_bullets(flaky)}\n\n"
        )
    if failing:
        text += (
            "The reference coder followed the spec on its own, and its program fails these "
            f"tests:\n\n{in_full(failing, calls)}\n\n"
            "Read the spec again as if you had not written the tests, and decide for each one:\n"
            "- the test asks for something the spec does not say: fix the test;\n"
            "- the spec can be read both ways: make it say which one is meant;\n"
            "- the program is wrong: leave the test, and explain the rule it broke in "
            "/outbox/answer.md without quoting the test.\n"
        )
    return text.strip()


def review(failing: Sequence[TestResult], rounds: int, calls: Sequence[Call] = ()) -> str:
    return (
        f"The coder has now failed on this {rounds} time(s) in a row. It knows only which "
        "criteria fail. This is what its program does:\n\n"
        f"{in_full(failing, calls)}\n\n"
        "Check your tests against the spec before you blame the code:\n"
        "- the test asks for something the spec does not say: fix the test;\n"
        "- the spec can be read both ways: make it say which one is meant;\n"
        "- the program is wrong: change nothing, and point the coder to the rule it breaks in "
        "/outbox/answer.md without quoting the test, its values or its name.\n"
    )


def not_delivered(values: Sequence[str], text: str, name: str = ANSWER) -> str:
    """``name`` is the file that ``text`` was in."""
    what = name.removesuffix(".md")
    return (
        f"Your {what} was not delivered, because it gives away values or names from hidden "
        f"files:\n\n{_bullets(repr(v) for v in values)}\n\nYou wrote:\n\n{_said(text)}\n\n"
        "Say the same with the rule itself, or with an example that no test uses. If it is a "
        "fixed text that the program has to print, put it into the spec, where everybody can read "
        f"it, and let the {what} only point there. Write the {what} to {OUTBOX}/{name} again."
    )


def build_failed(log: str) -> str:
    return (
        "The project does not build in a clean box, so nothing was tested:\n\n"
        f"```\n{log.strip()}\n```\n\nThe build sees only your files (not the ones .gitignore "
        "excludes) and what the contract installs."
    )


def dead(contract: Contract, bare: Call) -> str:
    """``bare`` is a start without arguments or input, and every other one ended like it."""
    printed = "\n".join(part.strip() for part in (bare.out, bare.err) if part.strip())
    return (
        "Your program ended the same way in every test, and it ends like that without any input, "
        "too. So it may not work at all. This is a start in a clean box:\n\n"
        f"```\n$ {shlex.join(contract.run)}\n{printed or '(it prints nothing)'}\n"
        f"[exit code {bare.code}]\n```\n\nThe box has your files (not the ones .gitignore "
        "excludes) at /work, and what the build made of them. If the program does what the spec "
        "says when you start it there, write how you start it to /outbox/question.md: the tests "
        "may use it in another way."
    )


def off_limits(paths: Sequence[str]) -> str:
    return (
        "Nothing was tested, because these files are not yours to change:\n\n"
        f"{_bullets(paths)}\n\nUndo those changes; the rest of your work stays."
    )


def secret(paths: Sequence[str]) -> str:
    return (
        "Nothing was tested, because there is a key or a login in these files, one that an agent "
        f"works with here:\n\n{_bullets(paths)}\n\nThey would be published with it. Take it out, "
        "and do not write down your environment or what is in your home directory."
    )


def nested(paths: Sequence[str]) -> str:
    return (
        "Nothing was tested, because these cannot be handed over:\n\n"
        f"{_bullets(paths)}\n\nThey are repositories inside the project. Remove their .git, or "
        "the whole folder if the project does not need it."
    )


def attributes(paths: Sequence[str]) -> str:
    return (
        "Nothing was tested, because these files are not yours to change:\n\n"
        f"{_bullets(paths)}\n\nA .gitattributes makes git rewrite other files when somebody checks "
        "the branch out. The user would get another program than the one that was tested. Undo "
        "those changes; the rest of your work stays."
    )


def verdict(contract: Contract, found: Verdict, *, timed_out: bool) -> str:
    """The only thing a coder ever learns about the hidden tests."""
    good = [c for c in contract.ids if c not in found.failed]
    lines = [f"{len(good)} of {len(contract.ids)} criteria pass.", ""]
    for criterion, hints in found.failing.items():
        lines.append(f"FAIL  {criterion}: {contract.describe(criterion)}")
        # Sorted, or their order would tell in which order the tests are.
        lines += [f"      hint: {hint}" for hint in sorted({" ".join(h.split()) for h in hints})]
    for criterion in found.held:
        lines.append(f"HELD  {criterion}: {contract.describe(criterion)}")
        lines.append("      the main checks pass, a held-back one does not: your program may fit")
        lines.append("      the cases you thought of rather than the rule in the spec")
    lines += [f"ok    {criterion}" for criterion in good]
    if timed_out:
        lines += ["", "The tests ran out of time: the program is far too slow, or it hangs."]
    if found.public:
        lines += [
            "",
            "Public tests that fail, in full. They count, too:",
            "",
            in_full(found.public),
        ]
    where = "for each criterion that fails" if found.failed else "for what these tests check"
    lines += [
        "",
        f"Read the spec again {where}. If your program already does what the spec says, do not "
        "bend it to please the tests: say so in /outbox/question.md.",
    ]
    return "\n".join(lines)


def no_answer(kind: str, *, spec_changed: bool, tests_changed: bool) -> str:
    """What a coder hears when the test writer looked at its case and wrote no answer, or ""."""
    if kind == "question" and spec_changed:
        return "The test writer replied by making the spec clearer. The difference is above."
    if kind == "question" and tests_changed:
        return (
            "The test writer read your question and corrected its tests. The spec as written is "
            "the answer. If your program does what it says, change nothing and end your turn."
        )
    if spec_changed or tests_changed or kind == "crosscheck":
        return ""  # the next run of the tests, or the difference in the spec, says it all
    about = "your question" if kind == "question" else "the tests your program fails"
    return (
        f"The test writer looked at {about} and changed nothing: the spec as written is the "
        "answer. Read the part it concerns once more, take it literally, and carry on."
    )
