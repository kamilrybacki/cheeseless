"""What a run of the tests means: for their author, and for a coder who must not learn them."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from itertools import product
from typing import Any

import pytest

from cheeseless import prompts, results
from cheeseless.contract import Contract, Criterion
from cheeseless.results import (
    Call,
    Report,
    TestResult,
    Verdict,
    always,
    held_back,
    judge,
)

OLD = Criterion("old", "Prints help.", regression=True)
CRITERIA = (Criterion("rows", "Counts rows."), Criterion("names", "Sorts names."), OLD)
CONTRACT = Contract("toy", "spec", CRITERIA, ("toy",))
SEEDS = [f"seed {number}" for number in range(60)]


def made(name: str, outcome: str = "passed", criteria: str = "rows", hint: str = "") -> TestResult:
    """A test's result; with a "/" in its name it is public. What must stay hidden says SECRET."""
    where = name if "/" in name else f"hidden/test_SECRET.py::test_{name}"
    call = Call(("SECRET",), "SECRET", 1, "SECRET", "SECRET")
    return TestResult(where, tuple(criteria.split()), outcome, hint, "SECRET", (call,))


FINE = tuple(made(f"{name}-{n}", "passed", name) for name in CONTRACT.ids for n in (1, 2))
OPEN = made("contract/test_open.py::test_a", "failed", hint="tabs")
FREE = made("contract/test_open.py::test_b", "failed", "")


# -- held back -----------------------------------------------------------------------------


@pytest.mark.parametrize("size", [2, 3, 4, 5, 6, 10, 31])
def test_the_seed_alone_decides_which_third_is_held_back(size: int) -> None:
    tests = tuple(made(str(number)) for number in range(size))
    failed = tuple(replace(test, outcome="failed") for test in reversed(tests))
    chosen = [held_back(seed, CONTRACT, Report(tests)) for seed in SEEDS]
    assert chosen == [held_back(seed, CONTRACT, Report(failed)) for seed in SEEDS]
    assert all(held and abs(len(held) - size / 3) < 1 for held in chosen)
    assert set().union(*chosen) == {test.id for test in tests}  # it can be any of them
    assert not set(chosen[0]).intersection(*chosen)


def test_every_criterion_has_one_held_back_and_a_public_test_never_is() -> None:
    report = Report((*FINE, OPEN, FREE, made("x", "failed", "unknown")))
    for seed in SEEDS:
        held = held_back(seed, CONTRACT, report)
        assert sorted(test.criterion for test in FINE if test.id in held) == sorted(CONTRACT.ids)
        assert len(held) == len(CONTRACT.ids)


# -- the verdict ---------------------------------------------------------------------------


def test_no_number_of_verdicts_tells_more_than_the_documentation_says() -> None:
    """A coder hears that a criterion passes, or that it fails, with the hints of failing tests
    that are not held back, or that only a held-back test fails. Whatever else differs between
    programs, how many tests fail and which of them are held back, the words are the same."""
    known = {"a": "tabs", "b": "tabs", "c": "quotes", "d": "", "e": "dates", "f": "names"}
    words = defaultdict(set)
    for seed, outcomes in product(SEEDS, product(("passed", "failed"), repeat=len(known))):
        pairs = zip(known.items(), outcomes, strict=True)
        report = Report((*(made(n, o, hint=hint) for (n, hint), o in pairs), *FINE[2:]))
        held = held_back(seed, CONTRACT, report)
        shown = frozenset(test.hint for test in report.failing() if test.id not in held)
        found = judge(CONTRACT, report, seed)
        text = prompts.verdict(CONTRACT, found, timed_out=False)
        assert "SECRET" not in f"{found}{text}"
        assert found.passed == (not report.failing())
        words[shown or bool(report.failing())].add(text)
    assert len(words) > 20
    assert {len(texts) for texts in words.values()} == {1}


@pytest.mark.parametrize("outcome", ["failed", "skipped", "not run"])
def test_a_criterion_passes_only_when_all_its_tests_ran_and_passed(outcome: str) -> None:
    assert judge(CONTRACT, Report(FINE), "seed") == Verdict()
    for test in FINE:
        tests = tuple(replace(t, outcome=outcome) if t is test else t for t in FINE)
        found = judge(CONTRACT, Report(tests), "seed")
        assert found.failed == (test.criterion,) and not found.passed
    assert judge(CONTRACT, Report(FINE[:4]), "seed").failing == {"old": ()}  # it has no tests


def test_a_public_test_counts_and_is_shown_in_full() -> None:
    found = judge(CONTRACT, Report((*FINE, OPEN)), "seed")
    assert found == Verdict({"rows": ("tabs",)}, public=(OPEN,))
    found = judge(CONTRACT, Report((*FINE, FREE)), "seed")
    assert found == Verdict(public=(FREE,)) and not found.passed


def test_a_hint_that_nobody_has_checked_is_not_passed_on() -> None:
    known, new = made("a", "failed", hint="tabs"), made("b", "failed", hint="SECRET")
    run = Report((known, new))
    assert results.only_checked(run, {"tabs"}) == Report((known, replace(new, hint="")))
    assert not any(test.hint for test in results.only_checked(run, ()).tests)


# -- tests that are not worth running --------------------------------------------------------

MALFORMED = {
    "nothing": (Report((*FINE, FREE)), ""),
    "no tests": (Report(), "there are no tests: put them in acceptance/hidden/test_*.py"),
    "a broken file": (Report(errors=("test_x.py: Error",)), "not be collected: test_x.py: Error"),
    "a file that hangs": (Report(timed_out=True), "the tests did not finish in 0 minutes"),
    "slow tests": (
        Report(FINE, timed_out=True, seconds=1203),
        "the tests did not finish in 20 minutes: they need fewer or shorter calls",
    ),
    "no criterion": (Report((*FINE, made("x", "passed", ""))), "test_x must have exactly one @"),
    "two criteria": (Report((*FINE, made("x", "passed", "rows old"))), "test_x must have exactly"),
    "a wrong one": (Report((*FINE, made("x", "passed", "row"))), "'row'; the criteria are: rows,"),
    "skipped": (Report((*FINE, made("x", "skipped"))), "test_x is skipped or expected to fail"),
    "too few": (Report(FINE[1:]), "criterion rows has 1 hidden test(s), it needs 2"),
    "too few that are hidden": (Report((*FINE[1:], OPEN)), "criterion rows has 1 hidden test(s)"),
}


@pytest.mark.parametrize(("report", "problem"), MALFORMED.values(), ids=MALFORMED)
def test_what_is_wrong_with_the_tests_is_named(report: Report, problem: str) -> None:
    found = results.malformed(CONTRACT, report)
    assert len(found) == bool(problem) and all(problem in text for text in found)


EARLY, IDLE = "already passes before any work", "passes for a program that does nothing"
GONE = "is marked as existing behaviour, but fails on the starting code: hidden/test_SECRET.py::"


@pytest.mark.parametrize(
    ("criterion", "start", "nothing", "problems"),
    [
        ("rows", "failed passed", "passed failed", ()),  # one test that can fail is enough
        ("rows", "passed passed", "failed failed", (EARLY,)),
        ("rows", "failed failed", "passed passed", (IDLE,)),
        ("rows", "passed passed", "passed passed", (EARLY, IDLE)),
        ("old", "passed passed", "failed passed", ()),
        ("old", "passed failed", "failed failed", (f"{GONE}test_2",)),
        ("old", "passed passed", "passed passed", (IDLE,)),
    ],
)
def test_tests_that_prove_nothing_are_named(
    criterion: str, start: str, nothing: str, problems: tuple[str, ...]
) -> None:
    def run(outcomes: str) -> Report:
        numbered = enumerate(outcomes.split(), 1)
        return Report(tuple(made(str(n), outcome, criterion) for n, outcome in numbered))

    found = results.too_weak(CONTRACT, run(start), run(nothing))
    expected = [f"criterion {criterion} {problem}" for problem in problems]
    assert [text[: len(e)] for text, e in zip(found, expected, strict=True)] == expected


def test_the_tests_have_to_be_the_same_in_every_run() -> None:
    """Otherwise a verdict could come from tests that nobody has checked."""
    first = Report((made("a"), made("b"), made("c"), OPEN))
    checked = results.named(first)
    assert results.other_tests(checked, first) == []
    failed = Report(tuple(replace(test, outcome="failed") for test in reversed(first.tests)))
    assert results.other_tests(checked, failed) == []
    second = Report((made("a"), made("b", criteria="names"), OPEN, made("d")))
    where = "hidden/test_SECRET.py::test_"
    assert results.other_tests(checked, second) == [
        f"{where}c is missing",
        f"{where}d is new",
        f"{where}b was for rows and is for names now",
    ]
    assert results.other_tests(checked, Report(timed_out=True)) == []  # it did not get that far
    assert results.other_tests({}, first) == []  # checked by an older version


def test_what_the_program_was_given() -> None:
    calls = (Call(("--sum", "a b"), "x\n1", 0, "", ""), Call(("--sum",), "", 0, "", ""))
    report = Report((replace(made("a"), calls=calls),), calls=(Call(("last",), "", 0, "", ""),))
    assert results.given(report).split("\n") == ["--sum", "a b", "x", "1", "", "last"]


def test_flaky_tests_are_those_with_two_different_outcomes() -> None:
    first = Report((made("a"), made("b"), made("c", "failed"), made("d", "failed")))
    second = Report((made("d", "failed"), made("c"), made("b", "not run"), made("a"), made("e")))
    assert results.flaky(first, first) == []
    assert results.flaky(first, second) == [made(name).id for name in "cbe"]


# -- a program that does not work at all -------------------------------------------------------


def ended(code: int = 1, out: str = "", err: str = "no such file", **more: Any) -> Call:
    return Call(("x",), "in", code, out, err, **more)


def test_a_program_that_always_ends_the_same_way() -> None:
    def ran(*calls: Call, outcome: str = "failed") -> Report:
        silent = replace(made("b", "failed"), calls=())
        return Report((replace(made("a", outcome), calls=calls), silent))

    dead = ended()
    assert always(ran(dead, replace(dead, args=("--other",), stdin=""))) == dead
    assert always(ran(ended(0, "", ""), ended(0, "", ""))) == ended(0, "", "")
    assert always(ran()) is None
    assert always(ran(dead, ended(2))) is None
    assert always(ran(dead, ended(out="something"))) is None
    assert always(ran(dead, outcome="passed")) is None
    assert always(ran(ended(timed_out=True))) is None  # it hangs: that is said elsewhere
