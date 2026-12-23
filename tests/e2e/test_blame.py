"""Whoever is told that something is wrong is the one who can do something about it."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import Any

import pytest

from cheeseless import loop as loops
from cheeseless.results import Report
from cheeseless.sandbox import Box, Done
from cheeseless.state import CODER, REFERENCE, WRITER
from tests.e2e.world import CRITERIA, GOOD, TESTS, World, writes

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


def test_a_failure_that_comes_and_goes_is_decided_by_a_third_run(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world.happy()
    world.play(CODER, writes("slug.py", GOOD + "\n# steadier\n"))
    works, runs = loops.suite.run_suite, []

    def shaky(*args: Any, **kwargs: Any) -> Report:
        report: Report = works(*args, **kwargs)
        if CODER not in world.state.tree or world.state.rounds:
            return report
        runs.append(report)
        first, *others = report.tests
        failed = replace(first, outcome="failed" if len(runs) != 2 else "passed")
        return replace(report, tests=(failed, *others))

    monkeypatch.setattr(loops.suite, "run_suite", shaky)
    world.finish()
    assert len(runs) == 3 and "FAIL  join" in world.prompts(CODER)[1]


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
    assert "the project as it is now does not build in a box: $ ls /nowhere" in step.reason
