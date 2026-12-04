"""Which public criteria a failed smoke run names (ids only, never test names)."""

from cheeseless.domain.evaluation import (
    CollectedTest,
    SuiteRun,
    TestOutcome,
    smoke_failed_criteria,
)

P, F = TestOutcome.PASSED, TestOutcome.FAILED


def _suite(outcomes, *, errors=()) -> SuiteRun:  # type: ignore[no-untyped-def]
    collected = (
        CollectedTest("c/t.py::a", ("beta",)),
        CollectedTest("c/t.py::b", ("alpha",)),
        CollectedTest("c/t.py::c", ("alpha",)),
        CollectedTest("c/t.py::d", ()),
    )
    return SuiteRun(collected, outcomes, tuple(errors))


def test_failed_and_missing_outcomes_name_their_criteria_sorted() -> None:
    suite = _suite({"c/t.py::a": F, "c/t.py::b": P, "c/t.py::d": P})  # c has no outcome
    assert smoke_failed_criteria(suite) == ("alpha", "beta")


def test_skipped_and_error_outcomes_count_as_failing() -> None:
    suite = _suite(
        {"c/t.py::a": TestOutcome.SKIPPED, "c/t.py::b": TestOutcome.ERROR, "c/t.py::c": P}
    )
    assert smoke_failed_criteria(suite) == ("alpha", "beta")


def test_all_passing_names_nothing() -> None:
    suite = _suite({f"c/t.py::{n}": P for n in "abcd"})
    assert smoke_failed_criteria(suite) == ()


def test_collection_error_names_no_criterion_but_passing_tests_stay_clean() -> None:
    suite = _suite({"c/t.py::a": P, "c/t.py::b": P, "c/t.py::c": P}, errors=["c/broken.py"])
    assert smoke_failed_criteria(suite) == ()


def test_collection_error_with_unrun_tests_names_no_criterion() -> None:
    suite = SuiteRun(
        (CollectedTest("c/t.py::a", ("alpha",)), CollectedTest("c/t.py::b", ("beta",))),
        None,
        ("c/broken.py",),
    )
    assert smoke_failed_criteria(suite) == ()


def test_invalid_criterion_marker_is_not_an_id() -> None:
    suite = SuiteRun(
        (CollectedTest("c/t.py::a", ("<invalid criterion marker>",)),), {"c/t.py::a": F}
    )
    assert smoke_failed_criteria(suite) == ()
