"""Tests that are a command: its report counts only if it adds up and nobody else wrote into it."""

from __future__ import annotations

from sabotage import Case

COMMAND = "inside/command.py"
LIES = "tests/test_suite.py::test_a_command_whose_report_does_not_add_up"
READS = "tests/test_command.py::"
ALONE = "assert any(why in error"

CASES = [
    Case(
        what="a program cannot write into the report about it",
        file=COMMAND,
        old='answer[name] = "" if place == ours else answer[name]',
        new="pass",
        test=f"{LIES}[the program reports]",
        says="assert why in",
    ),
    Case(
        what="a report without a plan is an error",
        file=COMMAND,
        old="        if self.plan is None:\n",
        new="        if False:\n",
        test=f"{READS}test_a_report_that_does_not_add_up_is_an_error[nothing planned]",
        says="have no plan",
    ),
    Case(
        what="fewer results than planned are an error",
        file=COMMAND,
        old="elif len(numbers) != self.plan or sorted(numbers) != [*range(1, self.plan + 1)]:",
        new="elif len(numbers) > self.plan:",
        test=f"{LIES}[fewer than planned]",
        says="assert why in",
    ),
    Case(
        what="a parent that fails alone is an error",
        file=COMMAND,
        old="        if not (point.good or reason or any(",
        new="        if not (True or reason or any(",
        test=f"{READS}test_a_report_that_does_not_add_up_is_an_error[a parent that fails alone]",
        says=ALONE,
    ),
    Case(
        what="a block of details hides no result that comes later",
        file=COMMAND,
        old="            if not line or line.startswith(block):\n",
        new="            if True:\n",
        test=f"{READS}test_what_is_no_result",
        says='"b": "failed"',
    ),
    Case(
        what="fewer tests than a JUnit file says are an error",
        file=COMMAND,
        old='    if _count(suite, "tests") > listed:\n',
        new="    if False:\n",
        test=f"{READS}test_a_file_that_does_not_add_up_is_an_error[fewer than it says]",
        says=ALONE,
    ),
    Case(
        what="a command that fails without a failing test is an error",
        file=COMMAND,
        old="    if status and not failing:\n",
        new="    if False:\n",
        test=f"{LIES}[it fails and says why not]",
        says="assert why in",
    ),
    Case(
        what="a program that was stopped has to fail a test",
        file=COMMAND,
        old="    if run.stopped and not failing:\n",
        new="    if False:\n",
        test="tests/test_suite.py::test_a_program_that_was_stopped_has_to_fail_a_test",
        says="not enough values to unpack",
    ),
    Case(
        what="no test of a command is public, whatever its name says",
        file="suite.py",
        old='replace(t, id=f"./{t.id}") if t.public else t',
        new="t",
        test="tests/test_suite.py::test_no_test_of_a_command_is_public",
        says="('contract/x [greets] a', True)",
    ),
    Case(
        what="a crosscheck with fewer tests is no agreement",
        file="loop.py",
        old="names = [*shaky, *(t.id for t in failing), *errors, *others]",
        new="names = [*shaky, *(t.id for t in failing), *errors]",
        test="tests/e2e/test_blame.py::"
        "test_tests_that_are_missing_from_a_run_never_pass[reference-short]",
        says="AssertionError",
    ),
    Case(
        what="a name that stands elsewhere in the tests, too, goes back",
        file="loop.py",
        old="if value := self._told_by(hint, start):",
        new='if value := "":',
        test="tests/isolation/test_any_language.py::test_a_name_that_gives_something_away",
        says="not enough values to unpack",
    ),
    Case(
        what="a name that depends on the program goes back",
        file="loop.py",
        old="            if hint not in start.hints\n",
        new="            if False\n",
        test="tests/isolation/test_any_language.py::test_a_name_that_gives_something_away",
        says="tells the coder something else",
    ),
    Case(
        what="a crosscheck that does not end is no agreement",
        file="loop.py",
        old="        if late and not (failing or errors):\n",
        new="        if False:\n",
        test="tests/e2e/test_blame.py::"
        "test_tests_that_are_missing_from_a_run_never_pass[reference-hangs]",
        says="AssertionError",
    ),
]
