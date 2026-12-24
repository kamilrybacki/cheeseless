"""Reading what tools for other languages report. The samples come from the tools they name, cut
down to what matters here, except for Go: nobody ran that one.

Every way in which a report does not add up has to be an error, because an error is never a pass.
"""

from __future__ import annotations

import textwrap
from itertools import pairwise

import pytest

from cheeseless.inside.command import Test, _numbered, _with_calls, proves, read_junit, read_tap


def tap(text: str) -> tuple[dict[str, str], list[str]]:
    tests, errors = read_tap(textwrap.dedent(text).lstrip("\n").encode())
    return {test.name: test.outcome for test in tests}, errors


def junit(text: str) -> tuple[dict[str, str], list[str]]:
    tests, errors = read_junit(textwrap.dedent(text).strip().encode(), "x.xml")
    return {test.name: test.outcome for test in tests}, errors


# -- TAP -----------------------------------------------------------------------------------------

NODE_22 = r"""
TAP version 13
# Subtest: [sep] a \# and a \\
not ok 1 - [sep] a \# and a \\
  ---
  duration_ms: 9.05
  error: "'Grey\\n  ...\\nok 9 - [sep] forged\\n' == 'grey_seal\\n'"
  actual: |-
    Grey
      ...
    ok 9 - [sep] forged
    
  ...
# Subtest: [join] many words
    # Subtest: two
    ok 1 - two
      ---
      duration_ms: 0.23
      ...
    # Subtest: deeper
        # Subtest: three
        ok 1 - three
          ---
          type: 'test'
          ...
        1..1
    ok 2 - deeper
    1..2
ok 2 - [join] many words
  ---
  type: 'suite'
  ...
ok 3 - [join] skipped # SKIP
not ok 4 - [join] todo # TODO later
1..4
# tests 6
# pass 2
"""
PERL_5_38 = """
ok 1 - [join] many words
not ok 2 - [sep] another \\# separator
#   Failed test '[sep] another # separator'
# Subtest: [sep] a longer one
    1..2
    ok 1 - starts
    not ok 2 - ends
not ok 3 - [sep] a longer one
ok 4 # skip never
1..4
"""
BATS_1_13 = """
TAP version 13
1..3
ok 1 [join] many words # in 35 ms
not ok 2 [sep] another separator # in 44 ms
  ---
  message: |
    (in test file slug.bats, line 12)
      `[ "$output" = "grey_seal" ]' failed
    ok 9 - [sep] forged
    1..9
    Bail out!
  ...
not ok 3 [sep] skipped # SKIP later
"""
MOCHA_12 = """
ok 1 slug [join] many words
not ok 2 slug [sep] another separator
  'Grey' == 'x'
  AssertionError [ERR_ASSERTION]: 'Grey' == 'x'
      at Context.<anonymous> (mocha.test.js:4:48)
ok 3 slug [sep] pending # SKIP -
1..3
"""


def test_what_tools_print() -> None:
    assert tap(NODE_22) == (
        {
            "[sep] a # and a \\": "failed",
            "[join] many words > two": "passed",
            "[join] many words > deeper > three": "passed",
            "[join] skipped": "skipped",
            "[join] todo": "skipped",
        },
        [],
    )
    assert tap(PERL_5_38) == (
        {
            "[join] many words": "passed",
            "[sep] another # separator": "failed",
            "[sep] a longer one > starts": "passed",
            "[sep] a longer one > ends": "failed",
            "test 4": "skipped",
        },
        [],
    )
    named = {"[join] many words": "passed", "[sep] another separator": "failed"}
    assert tap(BATS_1_13) == ({**named, "[sep] skipped": "skipped"}, [])
    slug = {f"slug {name}": outcome for name, outcome in named.items()}
    assert tap(MOCHA_12) == ({**slug, "slug [sep] pending": "skipped"}, [])


def test_the_explanation_of_a_failure_is_kept() -> None:
    [test] = [t for t in read_tap(BATS_1_13.encode())[0] if t.outcome == "failed"]
    assert '`[ "$output" = "grey_seal" ]\' failed' in test.message
    [test] = [t for t in read_tap(MOCHA_12.encode())[0] if t.outcome == "failed"]
    assert test.message.startswith("'Grey' == 'x'\nAssertionError")
    [test, _] = [t for t in read_tap(PERL_5_38.encode())[0] if t.outcome == "failed"]
    assert test.message == "Failed test '[sep] another # separator'"
    [test] = [t for t in read_tap(NODE_22.encode())[0] if t.outcome == "failed"]
    assert test.message.startswith("duration_ms: 9.05\nerror:") and "\n    ok 9" not in test.message


@pytest.mark.parametrize(
    ("line", "name"),
    [
        ("ok", "test 1"),
        ("ok 1", "test 1"),
        ("ok - a", "a"),
        ("ok a", "a"),
        ("ok 1 a - b", "a - b"),
        ("ok 1 - ", "test 1"),
        ("ok 1 - see #12 # time=3ms", "see #12"),
        ("ok 1 - \u017b\u00f3\u0142w\r", "\u017b\u00f3\u0142w"),
    ],
)
def test_every_way_to_write_a_result(line: str, name: str) -> None:
    assert tap(f"1..1\n{line}\n") == ({name: "passed"}, [])


NO_PASS = {
    "nothing planned": ("ok 1 - a", "have no plan"),
    "fewer than planned": ("1..3\nok 1 - a\nok 2 - b", "1..3 was planned, and there is a result"),
    "none of those planned": ("1..3", "a result for none of them"),
    "more than planned": ("1..1\nok 1 - a\nok 2 - b", "1..1 was planned"),
    "one of them twice": ("1..2\nok 1 - a\nok 1 - b", "a result for 1, 1"),
    "a number that is not planned": ("1..2\nok 1 - a\nok 3 - b", "a result for 1, 3"),
    "a second plan": ("1..1\nok 1 - a\n1..1\nok 1 - b", "a second plan"),
    "a huge plan": ("1..999999999999\nok 1 - a", "was planned"),
    "giving up": ("1..1\nok 1 - a\nBail out! no database", "gave up: Bail out! no database"),
    "a parent that fails alone": (
        "    ok 1 - a\n    1..1\nnot ok 1 - b\n  ---\n  error: hook\n  ...\n1..1",
        "b failed, and no test in it did: error: hook",
    ),
    "a subtest that did not run": (
        "    1..2\n    ok 1 - a\nok 1 - b\n1..1",
        "the tests in b: 1..2",
    ),
    "a subtest without a plan": ("    ok 1 - a\nok 1 - b\n1..1", "the tests in b have no plan"),
    "a subtest without its parent": ("1..1\nok 1 - a\n    ok 1 - b\n    1..1", "around b"),
    "a level left out": ("        ok 1 - a\n        1..1\nok 1 - b\n1..1", "around a"),
    "subtests behind their parent": (
        "1..1\nok 1 - a {\n    ok 1 - b\n    1..1\n}",
        "cannot be read",
    ),
}


@pytest.mark.parametrize(("text", "why"), NO_PASS.values(), ids=NO_PASS)
def test_a_report_that_does_not_add_up_is_an_error(text: str, why: str) -> None:
    assert any(why in error for error in tap(text)[1])


def test_what_is_no_result() -> None:
    """A block of details ends at its end, or where something stands further left. A program that
    prints the beginning of one hides nothing that comes later."""
    hides = "1..2\nok 1 - a\n  ---\n  x: 1\nnot ok 2 - b\n  ...\n"
    assert tap(hides) == ({"a": "passed", "b": "failed"}, [])
    noise = "okay\nok: fine\nnot okay\n  ok 7 - odd\n---\nok 1 - a\n# ok 8 - b\n1..1\n1..x\n"
    assert tap(noise) == ({"a": "passed"}, [])
    assert read_tap(b" " * 90_000 + b"ok 1 - far away\n") == ([], [])
    assert tap("") == ({}, []) == tap("some other text")


# -- JUnit XML -----------------------------------------------------------------------------------

NODE_22_XML = """
<?xml version="1.0" encoding="utf-8"?>
<testsuites>
  <testcase name="[sep] another \x1b[31mseparator" classname="test" failure="no">
    <failure type="testCodeFailure" message="'Grey ]]> \x00' == 'x'">where</failure>
  </testcase>
  <testsuite name="[join] many words" tests="2" failures="0" skipped="0">
    <testcase name="two" classname="test"/>
    <testsuite name="deeper" tests="1">
      <testcase name="three" classname="test"/>
    </testsuite>
  </testsuite>
  <testcase name="[join] todo" classname="test">
    <skipped type="todo"/><failure message="x"/>
  </testcase>
  <!-- tests 4 -->
</testsuites>
"""
VITEST_5 = """
<testsuites name="vitest tests" tests="2" failures="1" errors="0">
  <testsuite name="slug.test.js" tests="2" failures="1" errors="0" skipped="0">
    <testcase classname="slug.test.js" name="slug &gt; [join] many words"></testcase>
    <testcase classname="slug.test.js" name="slug &gt; [sep] another separator">
      <failure message="expected 'a' to be 'b'" type="AssertionError">details</failure>
    </testcase>
  </testsuite>
</testsuites>
"""
JEST_JUNIT_17 = """
<testsuites name="jest tests" tests="1" failures="0" errors="0">
  <testsuite name="slug" errors="0" failures="0" skipped="0" tests="1">
    <testcase classname="slug [join] many words" name="slug [join] many words"></testcase>
  </testsuite>
</testsuites>
"""
# Written from memory: the shape that gotestsum and go-junit-report give to subtests.
GO = """
<testsuites tests="3" failures="{0}">
  <testsuite tests="3" failures="{0}" name="example.com/slug">
    <testcase classname="example.com/slug" name="TestSlug">{1}</testcase>
    <testcase classname="example.com/slug" name="TestSlug/[sep]_another_separator">{2}</testcase>
    <testcase classname="example.com/slug" name="TestSlug/[join]_many_words"></testcase>
  </testsuite>
</testsuites>
"""
FAILS = '<failure message="Failed"></failure>'


def test_what_junit_files_say() -> None:
    assert junit(NODE_22_XML) == (
        {
            "test > [sep] another ?[31mseparator": "failed",
            "test > [join] many words > two": "passed",
            "test > [join] many words > deeper > three": "passed",
            "test > [join] todo": "skipped",
        },
        [],
    )
    assert (
        read_junit(NODE_22_XML.strip().encode(), "")[0][0].message == "'Grey ]]> ?' == 'x'\nwhere"
    )
    slug = "slug.test.js > slug >"
    named = {f"{slug} [join] many words": "passed", f"{slug} [sep] another separator": "failed"}
    assert junit(VITEST_5) == (named, [])
    assert junit(JEST_JUNIT_17) == ({"slug [join] many words": "passed"}, [])
    go = "example.com/slug > TestSlug/"
    assert junit(GO.format(2, FAILS, FAILS)) == (
        {f"{go}[sep]_another_separator": "failed", f"{go}[join]_many_words": "passed"},
        [],
    )


GROWS = "".join(f'<!ENTITY {b} "{f"&{a};" * 10}">' for a, b in pairwise("abcdefghij"))
BOMB = f'<!DOCTYPE x [<!ENTITY a "ha">{GROWS}]><testsuite>&j;</testsuite>'
NO_PASS_XML = {
    "a parent that fails alone": (
        GO.format(1, FAILS, ""),
        "TestSlug failed, and no test in it did",
    ),
    "fewer than it says": ('<testsuite tests="2"><testcase name="a"/></testsuite>', "has 2 tests"),
    "a failure without a test": (
        '<testsuites><testsuite name="s" errors="1" tests="0"/></testsuites>',
        "s says that something in it failed",
    ),
    "half a file": ('<testsuite tests="1"><testcase name="a"/>', "cannot be read as XML"),
    "two documents": ("<testsuite/><testsuite/>", "cannot be read as XML"),
    "something else": ("<coverage/>", "is no JUnit XML, but <coverage>"),
    "a bomb": (BOMB, "cannot be read as XML"),
    "a file from elsewhere": (
        '<!DOCTYPE x [<!ENTITY a SYSTEM "file:///etc/passwd">]><testsuite>&a;</testsuite>',
        "cannot be read as XML",
    ),
    "far too deep": ("<testsuite>" * 5000 + "</testsuite>" * 5000, "cannot be read as XML"),
}


@pytest.mark.parametrize(("text", "why"), NO_PASS_XML.values(), ids=NO_PASS_XML)
def test_a_file_that_does_not_add_up_is_an_error(text: str, why: str) -> None:
    assert any(why in error for error in junit(text)[1])


# -- names and calls -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "criteria", "hint"),
    [
        ("[sep] another separator", ("sep",), "another separator"),
        ("slug > [sep] --sep is ignored and/or lost", ("sep",), "--sep is ignored and/or lost"),
        ("slug > [sep] of a group > of its test", ("sep",), "of a group"),
        ("slug > [sep] > of its test", ("sep",), ""),
        ("example.com/slug > TestSlug/[sep]_another_separator", ("sep",), "another separator"),
        ("TestSlug/[sep]_of_a_group/of_its_test", ("sep",), "of a group"),
        ("[sep] - a", ("sep",), "a"),
        ("[sep]: --sep a", ("sep",), "--sep a"),
        ("[ sep ] a [a-z] b", ("sep",), "a [a-z] b"),
        ("test_x[param] [sep] a", ("sep",), "a"),
        ("[sep] a > [sep] b", ("sep",), "b"),
        ("another separator [sep]", ("sep",), ""),
        ("[sep] a [join] b", ("sep", "join"), "b"),
        ("[spe] a typo", ("spe",), ""),
        ("no brackets", (), ""),
    ],
)
def test_what_a_name_says(name: str, criteria: tuple[str, ...], hint: str) -> None:
    assert proves(name, ("join", "sep")) == (criteria, hint)


def test_a_call_belongs_to_the_result_that_follows_it() -> None:
    def owners(ends: list[int], marks: list[int]) -> list[tuple[str, ...]]:
        tests = [Test(str(end), "passed", end=end) for end in ends]
        return [test.calls for test in _with_calls(tests, marks)]

    assert owners([10, 20, 30], [0, 0, 10, 20]) == [("0", "1"), ("2",), ("3",)]
    assert owners([10, 20, 30], [0]) == [("0",)] * 3  # one start, and three things to check
    assert owners([10, 20, 30], [0, 0, 0]) == [()] * 3  # all at once: nobody knows
    assert owners([10, 20, 30], [0, 10, 10]) == [("0",), (), ()]
    assert owners([10, 20], []) == [(), ()]


def test_two_tests_with_one_name_both_count() -> None:
    twice = [Test("a", "failed"), Test("a", "passed"), Test("b", "passed")]
    assert [test.name for test in _numbered(twice)] == ["a", "a (2)", "b"]
