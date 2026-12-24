"""What keeps a verdict honest: a pass is earned, and nothing that did not pass is shipped."""

from sabotage import Case

CASES = [
    Case(
        what="outcomes only get worse, so a failure cannot be turned back into a pass",
        file="suite.py",
        old="if old is not None and old.outcome in _STUCK and outcome not in _STUCK:",
        new="if False and old is not None and old.outcome in _STUCK and outcome not in _STUCK:",
        test="tests/isolation/test_results.py::test_a_later_test_cannot_turn_a_failure_into_a_pass",
    ),
    Case(
        what="a result for a test that was never collected is an error",
        file="suite.py",
        old="if self.known is not None and name not in self.known:",
        new="if False and self.known is not None and name not in self.known:",
        test="tests/isolation/test_results.py::test_a_result_for_an_uncollected_test_is_an_error",
    ),
    Case(
        what="hidden files that can rig what pytest reports are named",
        file="results.py",
        old="    problems = []\n    for path in sorted(files):",
        new="    return []\n    problems = []\n    for path in sorted(files):",
        test="tests/isolation/test_results.py::test_a_file_that_can_rig_the_report_is_named",
    ),
    Case(
        what="each box has its own session, so a signal ends the box and not bubblewrap",
        file="sandbox.py",
        old='    args += ["--new-session"]\n',
        new="",
        test="tests/isolation/test_results.py::"
        "test_a_program_that_ends_its_own_box_is_an_ordinary_result",
    ),
    Case(
        what="the scrambled run that finds tests which ignore the program's output",
        file="loop.py",
        old="self._try(contract, tests, code, scramble=True)",
        new="self._try(contract, tests, code)",
        test="tests/isolation/test_results.py::"
        "test_loose_tests_are_flagged_to_the_writer_and_the_operator",
    ),
]
