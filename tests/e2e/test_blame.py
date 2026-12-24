"""Whoever is told that something is wrong is the one who can do something about it."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from itertools import product
from typing import Any

import pytest

from cheeseless import loop as loops
from cheeseless.results import Report
from cheeseless.sandbox import Box, Done
from cheeseless.state import CODER, OPERATOR, REFERENCE, WRITER
from tests.e2e.world import CRITERIA, GOOD, IGNORES_SEP, SPEC, TESTS, World, writes

HIDDEN = "acceptance/hidden/test_slug.py"
IN_DIST = CRITERIA.replace("[python3, slug.py]", "[python3, dist/slug.py]")


@pytest.mark.parametrize("role", [REFERENCE, CODER])
def test_a_bad_moment_of_this_machine_is_no_news_for_anybody(
    world: World, monkeypatch: pytest.MonkeyPatch, role: str
) -> None:
    """One start of a correct program is killed, as the kernel does when memory runs out."""
    world.happy()
    works, killed = loops.suite.run, []

    def runs(box: Box, command: Sequence[str], **kwargs: Any) -> Done:
        done = works(box, command, **kwargs)
        if killed or "slug.py" not in command or role not in world.state.tree:
            return done
        killed.append(command)
        return Done(137)

    monkeypatch.setattr(loops.suite, "run", runs)
    world.finish()
    assert killed and [len(world.prompts(r)) for r in (WRITER, REFERENCE, CODER)] == [1, 1, 1]


@pytest.mark.parametrize(
    ("fails", "late"),
    [
        ((0, None, 0), False),  # which test fails in each run, if one does
        ((0, 1, 2), False),  # no test fails twice, and still no run was green
        ((0, 1, None), False),
        ((0, 1), True),
    ],
)
def test_a_program_passes_only_when_whole_runs_are_green(
    world: World, monkeypatch: pytest.MonkeyPatch, fails: tuple[int | None, ...], late: bool
) -> None:
    world.happy()
    world.play(CODER, writes("slug.py", GOOD + "\n# steadier\n"))
    works, runs = loops.suite.run_suite, []

    def shaky(*args: Any, **kwargs: Any) -> Report:
        report: Report = works(*args, **kwargs)
        if CODER not in world.state.tree or world.state.rounds:
            return report
        wrong = fails[len(runs)]
        runs.append(wrong)
        tests = [
            replace(test, outcome="failed") if number == wrong else test
            for number, test in enumerate(report.tests)
        ]
        return replace(report, tests=tuple(tests), timed_out=late and len(runs) == len(fails))

    monkeypatch.setattr(loops.suite, "run_suite", shaky)
    world.finish()
    told = world.prompts(CODER)[1]
    assert (
        len(runs) == len(fails)
        and "1 of 2 criteria pass" in told
        and ("out of time" in told) == late
    )


def test_a_program_that_is_used_in_another_way_than_the_tests_do(world: World) -> None:
    """It answers every test with its usage. First its author is asked, then the test writer."""
    usage = 'import sys\nif len(sys.argv) != 2: sys.exit("usage: slug.py LINE")\n'
    tests = TESTS.replace('["--sep", "_"], ', "").replace('["--sep", "::"], ', "")
    world.play(WRITER, writes(HIDDEN, tests), writes(HIDDEN, TESTS))
    world.play(REFERENCE, writes("slug.py", usage), "pass", writes("slug.py", GOOD))
    world.play(CODER, writes("slug.py", GOOD))
    world.run()
    assert "ended the same way in every test" in world.prompts(REFERENCE)[1]
    assert "its program fails these tests" in world.prompts(WRITER)[1]
    assert "usage: slug.py LINE" in world.prompts(WRITER)[1]


def test_a_program_that_cannot_start_is_explained_to_its_author_alone(world: World) -> None:
    """Its files are ignored by git, so they are not handed over. Nobody could guess that."""
    world.put(".gitignore", "dist/\n")
    world.git("add", ".gitignore")
    world.git("commit", "-q", "-m", "ignore")
    world.contract(criteria=IN_DIST)
    world.play(WRITER, writes(HIDDEN, TESTS))
    for role in (REFERENCE, CODER):
        world.play(role, writes("dist/slug.py", GOOD), writes(".gitignore", ""))
    world.finish()
    assert len(world.prompts(WRITER)) == 1
    for role in (REFERENCE, CODER):
        told = world.prompts(role)[1]
        assert "$ python3 dist/slug.py\n" in told and "No such file or directory" in told
        assert ".gitignore excludes" in told and "Quiet Harbour" not in told
    assert "review" not in world.steps()


def test_an_error_that_depends_on_the_arguments_goes_to_the_test_writer(world: World) -> None:
    """The tests use an option that the spec does not have: that is not the program's fault."""
    strict = GOOD.replace("args = sys.argv[1:]\n", 'args = sys.argv[1:]\nif args: sys.exit("no")\n')
    tests = TESTS.replace("candidate.run(stdin", 'candidate.run(["--quiet"], stdin')
    world.play(WRITER, writes(HIDDEN, tests), writes(HIDDEN, TESTS))
    world.play(REFERENCE, writes("slug.py", strict), writes("slug.py", GOOD))
    world.play(CODER, writes("slug.py", GOOD))
    world.play(WRITER, "answer('With --sep X words are joined with X.')")
    world.finish()
    assert "its program fails these tests" in world.prompts(WRITER)[1]


def test_tests_that_do_not_finish_are_not_a_disagreement_about_the_spec(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.happy()
    world.play(WRITER, writes(HIDDEN, TESTS + "\n# smaller\n"))
    works = loops.suite.run_suite

    def slow(*args: Any, **kwargs: Any) -> Report:
        report: Report = works(*args, **kwargs)
        if REFERENCE not in world.state.tree or len(world.prompts(WRITER)) > 1:
            return report
        *others, last = report.tests
        late = replace(last, outcome="not run", calls=())
        return replace(report, tests=(*others, late), timed_out=True)

    monkeypatch.setattr(loops.suite, "run_suite", slow)
    world.finish()
    assert "All tests together have 2 minutes" in world.prompts(WRITER)[1]
    told = [e for e in world.task.journal.events() if e["type"] == "crosschecked"]
    assert [e["late"] for e in told] == [2, 0]


@pytest.mark.parametrize(
    ("role", "cut"),
    [*product((REFERENCE, CODER), ("late", "short")), (REFERENCE, "hangs")],
)
def test_tests_that_are_missing_from_a_run_never_pass(
    world: World, monkeypatch: pytest.MonkeyPatch, role: str, cut: str
) -> None:
    """Of tests that are a command, nobody knows which ones there are before the command has ended.
    So a run that is cut off, or shorter than the first one, looks fine as far as it goes. And so
    does one in which all tests are done, but something hangs."""
    works, late = loops.suite.run_suite, cut != "short"

    def fewer(contract: Any, tests: Any, code: Any, *args: Any, **kwargs: Any) -> Report:
        report = works(contract, tests, code, *args, **kwargs)
        if not (code / "cut.txt").exists():
            return report
        left = {"late": (), "short": report.tests[1:], "hangs": report.tests}[cut]
        return replace(report, tests=left, timed_out=late)

    monkeypatch.setattr(loops.suite, "run_suite", fewer)
    world.happy()
    first = writes("slug.py", GOOD) + writes("cut.txt", "")
    world.scenes.joinpath(role, "1.py").write_text(first)
    if role == CODER and late:
        world.play(CODER, "shell('rm /work/cut.txt')\n")
        world.finish()
        assert "0 of 2 criteria pass" in world.prompts(CODER)[1]
        assert "The tests ran out of time" in world.prompts(CODER)[1]
        return
    step = world.run()
    assert (step.kind, step.needs) == ("wait", "stalled")
    letters = [e for e in world.task.journal.events() if e["type"] == "mail"]
    [text] = [letter["text"] for letter in letters if letter["to"] == WRITER]
    short = f"The tests that ran on the {role}'s program are not the ones that were checked"
    assert ("did not finish in that" if late else short) in text
    assert not any(letter["kind"] == "verdict" for letter in letters)


def test_what_a_role_wrote_before_its_turn_failed_still_arrives(world: World) -> None:
    world.happy()
    asks = "ask('sep: may X be empty?')\nsys.exit('out of credits')\n"
    world.scenes.joinpath(REFERENCE, "1.py").write_text(asks)
    world.play(REFERENCE, writes("slug.py", GOOD))
    world.play(WRITER, "answer('X is never empty.')")
    world.finish()
    assert "/outbox too" in world.prompts(REFERENCE)[1]
    assert "may X be empty?" in world.prompts(WRITER)[1]
    assert "X is never empty." in world.prompts(REFERENCE)[2]
    # What was delivered is not delivered again.
    assert "/outbox is empty again" in world.prompts(REFERENCE)[2]


def test_a_project_that_does_not_build_here_cannot_show_what_it_does_already(world: World) -> None:
    broken = CRITERIA.replace("run:", "build: [[ls, /nowhere/to/be/found]]\nrun:")
    world.contract(criteria=f"{broken}    regression: true\n")
    world.play(WRITER, writes(HIDDEN, TESTS))
    step = world.run()
    assert (step.needs, len(world.prompts(WRITER))) == ("machine", 1)
    assert "does not build in a box" in step.reason and "does sep already" in step.reason
    assert "$ ls /nowhere" in step.reason


def test_a_test_writer_can_take_its_mark_back(world: World) -> None:
    """The build needs what is still to be written, so nothing can be known to work already."""
    needs = CRITERIA.replace("run:", "build: [[cp, slug.py, built.py]]\nrun:")
    world.contract(criteria=needs)
    path = "acceptance/contract/criteria.yaml"
    world.play(WRITER, writes(HIDDEN, TESTS) + writes(path, f"{needs}    regression: true\n"))
    world.play(WRITER, writes(path, needs))
    world.play(REFERENCE, writes("slug.py", GOOD))
    world.play(CODER, writes("slug.py", GOOD))
    world.finish()
    assert "does sep already, as `regression: true` says" in world.prompts(WRITER)[1]


def test_the_operators_mark_is_not_the_test_writers_to_take_back(world: World) -> None:
    broken = CRITERIA.replace("run:", "build: [[ls, /nowhere]]\nrun:")
    world.contract(criteria=f"{broken}    regression: true\n")
    clearer = writes("acceptance/contract/spec.md", f"{SPEC}\nX is never empty.\n")
    world.play(WRITER, writes(HIDDEN, TESTS) + clearer)
    assert (world.run().needs, len(world.prompts(WRITER))) == ("machine", 1)


def test_each_program_is_reviewed_with_its_own_failures(world: World) -> None:
    dead = "import sys\nsys.exit('the reference is broken')\n"
    world.play(WRITER, writes(HIDDEN, TESTS), "answer('Read the rule about --sep.')")
    world.play(REFERENCE, *(writes("slug.py", text) for text in (GOOD, dead, GOOD)))
    world.play(CODER, writes("slug.py", IGNORES_SEP), "pass", writes("slug.py", GOOD))
    while world.state.rounds == 0:
        world.run(one=True)
    letter = {"type": "mail", "from": OPERATOR, "to": REFERENCE, "kind": "message"}
    world.task.journal.append("tell", [{**letter, "text": "Simplify it."}])
    world.finish()
    asked = world.prompts(WRITER)[1]
    assert "The coder has now failed" in asked and "the reference is broken" not in asked


def test_an_answer_that_nobody_asked_for_goes_to_whoever_is_stuck(world: World) -> None:
    dead = "import sys\nsys.exit('no')\n"
    world.play(WRITER, writes(HIDDEN, TESTS), "pass", "answer('It reads stdin.')")
    world.play(REFERENCE, writes("slug.py", dead))
    assert world.run().needs == "stalled"
    turns = len(world.prompts(REFERENCE))
    letter = {"type": "mail", "from": OPERATOR, "to": WRITER, "kind": "message"}
    world.task.journal.append("tell", [{**letter, "text": "Explain how it gets its input."}])
    world.run()
    assert "It reads stdin." in world.prompts(REFERENCE)[turns]


def test_tests_that_one_program_breaks_go_back_to_the_test_writer(world: World) -> None:
    fragile = (
        TESTS
        + """

@pytest.mark.criterion("sep")
def test_plus(candidate):
    out = candidate.run(["--sep", "+"], stdin="Hidden Heron\\n").stdout
    if "*" in out:
        pytest.exit("Hidden Heron is unexpected")
    assert out == "hidden+heron\\n"
"""
    )
    stars = GOOD.replace("print(sep", 'print(sep.replace("+", "*")')
    world.play(WRITER, writes(HIDDEN, fragile), writes(HIDDEN, TESTS))
    world.play(REFERENCE, writes("slug.py", GOOD))
    world.play(CODER, writes("slug.py", stars))
    world.finish()
    asked = world.prompts(WRITER)[1]
    assert "tests on the coder's program broke off" in asked and "Hidden Heron" in asked
    assert len(world.prompts(CODER)) == 1
