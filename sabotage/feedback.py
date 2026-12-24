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
        old="told = self._told_by(start.hints, runs)",
        new="told = self._told_by([test.hint for test in start.tests], runs)",
        test="tests/e2e/test_attacks.py::"
        "test_a_public_text_that_gives_values_away_is_returned[tell]",
        says="IndexError",
    ),
    Case(
        what="what a test wants to see is no text, whatever the project as it is does",
        file="loop.py",
        old="                runs.append(nothing)\n",
        new="",
        test="tests/isolation/test_feedback.py::test_the_right_answer_is_no_text_for_the_coder",
        says="1 == 3",  # only the one that is an input as well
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
