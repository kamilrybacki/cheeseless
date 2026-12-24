"""What a failing test may tell the coder."""

from __future__ import annotations

from sabotage import Case

CASES = [
    Case(
        what="a hint that the check never saw is not delivered",
        file="loop.py",
        old="only_checked(report, self.state.hints)",
        new="report",
        test="tests/isolation/test_feedback.py::test_a_text_that_was_not_checked_is_not_delivered",
        says="something got out",
    ),
    Case(
        what="every text is checked, also one that no program has led to",
        file="loop.py",
        old="for hint, test in start.hints.items():",
        new="for hint, test in {t.hint: t.id for t in start.tests}.items():",
        test="tests/e2e/test_attacks.py::"
        "test_a_public_text_that_gives_values_away_is_returned[tell]",
        says="IndexError",
    ),
    Case(
        what="the order of the texts at the approval says nothing about hidden files",
        file="loop.py",
        old="hints = [] if found else sorted(start.hints)",
        new="hints = [] if found else list(start.hints)",
        test="tests/isolation/test_feedback.py::test_the_coder_hears_the_first_text_that_applies",
        says="== sorted(",
    ),
    Case(
        what="a held-back test says nothing when it fails",
        file="results.py",
        old="failing[cid] = tuple(t.hint for t in open_ones if t.hint)",
        new="failing[cid] = tuple(t.hint for t in bad if t.hint)",
        test="tests/isolation/test_feedback.py::test_the_coder_hears_the_first_text_that_applies",
        says="assert told(ignored) ==",
    ),
]
