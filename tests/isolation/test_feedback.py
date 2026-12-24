"""What a failing test tells the coder: the first text that applies and was checked, or nothing."""

from __future__ import annotations

import re
import zlib

from cheeseless.results import Report, TestResult, held_back
from cheeseless.state import CODER, REFERENCE, WRITER
from tests.isolation.kit import GOOD, IGNORES_SEP, Arena, writes

FILE = "hidden/test_told.py"
CASES = range(3)


def talking_tests(arena: Arena, more: str = "") -> str:
    """Three tests of --sep with texts of their own, and secrets everywhere but in the texts."""
    w = arena.secrets
    return writes(
        f"acceptance/{FILE}",
        f'''
import pytest

criterion, tell = pytest.mark.criterion, pytest.mark.tell
SEPS = ["{w.separator}", "{w.case}", "{w.variable}"]


@criterion("join", hint="several words")
@pytest.mark.parametrize("n", [1, 2])
def test_{w.test}(candidate, n):
    assert candidate.run(stdin="{w.first} {w.second}\\n").stdout == "{w.first}-{w.second}\\n"


@criterion("sep")
@tell("The text after --sep is found, but not only that.", when=lambda r: "{w.message}" in r.stdout)
@pytest.mark.parametrize("n", [
    pytest.param(n, marks=[
        tell(f"It seems to ignore --sep, case {{n}}.", when=lambda r: "-" in r.stdout),
        tell(f"Words are joined with the text after --sep, case {{n}}."),
    ])
    for n in {list(CASES)}
])
def test_sep_{w.test}(candidate, n):
    found = candidate.run(["--sep", SEPS[n]], stdin="{w.first} {w.second}\\n").stdout
    {more or "pass"}
    assert found == f"{w.first}{{SEPS[n]}}{w.second}\\n", "{w.message}"
''',
    )


def test_the_right_answer_is_no_text_for_the_coder(arena: Arena) -> None:
    """The text comes out of the table of cases, and out of the wrong column. On the project as it
    is, this test fails before it gets to compare what is printed."""
    w = arena.secrets
    tests = f"""
import pytest

CASES = [
    ("join", [], "{w.first} {w.second}", "{w.first}-{w.second}"),
    ("join", [], "{w.case} {w.variable}", "{w.case}-{w.variable}"),
    ("sep", ["--sep", "{w.separator}"], "{w.first} {w.second}", "{w.message}"),
    ("sep", ["--sep", "_"], "{w.message}", "{w.message}"),
]


@pytest.mark.parametrize("args, line, slug", [
    pytest.param(args, line, slug, marks=pytest.mark.criterion(criterion, hint=slug))
    for criterion, args, line, slug in CASES
])
def test_{w.test}(candidate, args, line, slug):
    result = candidate.run(args, stdin=line + "\\n")
    assert result.returncode == 0
    assert result.stdout == slug + "\\n"
"""
    arena.play(WRITER, writes(f"acceptance/{FILE}", tests))
    assert arena.run(one=True).kind == "turn"
    [checked] = arena.events("checked")
    assert len(checked["problems"]) == 3 and checked["hints"] == []  # two of them say the same
    assert all("explain the rule that is broken" in problem for problem in checked["problems"])


def held(arena: Arena) -> int:
    """The number of the --sep test that is held back in this task."""
    names = [f"{FILE}::test_sep_{arena.secrets.test}[{n}]" for n in CASES]
    report = Report(tuple(TestResult(name, ("sep",), "failed") for name in names))
    contract = arena.task.contract(arena.state.acceptance)
    [name] = held_back(arena.state.seed, contract, report)
    return names.index(name)


def test_the_coder_hears_the_first_text_that_applies(arena: Arena) -> None:
    arena.limits["review_after"] = 99
    arena.play(WRITER, talking_tests(arena))
    arena.play(REFERENCE, arena.program(REFERENCE))
    assert arena.run(auto_approve=False).needs == "approval"
    shown = arena.cheeseless("status", "--json").data["needs"]
    assert len(shown["hints"]) == 8 and "one of 8 texts" in shown["text"]
    assert shown["hints"] == sorted(shown["hints"])  # and not in the order of the hidden files
    arena.approve()
    silent = held(arena)
    # Which test is held back is known by now, so there can be a program that fails nothing else.
    word = [arena.secrets.separator, arena.secrets.case, arena.secrets.variable][silent]
    this = f"zlib.crc32(sep.encode()) == {zlib.crc32(word.encode())}"
    only_that = GOOD.replace("print(", f"import zlib\nif {this}: sep = '+'\nprint(")
    nothing = "import sys\nif '--sep' in sys.argv: sys.exit(1)\n" + GOOD
    for text in (IGNORES_SEP, nothing, only_that, GOOD):
        arena.play(CODER, arena.program(CODER, text))
    arena.finish()
    ignored, joined, only_held = arena.given(CODER)[1:]
    open_ones = [n for n in CASES if n != silent]
    assert told(ignored) == [f"It seems to ignore --sep, case {n}." for n in open_ones]
    assert told(joined) == [
        f"Words are joined with the text after --sep, case {n}." for n in open_ones
    ]
    assert "HELD  sep" in only_held and told(only_held) == []


def told(prompt: str) -> list[str]:
    """The hints of the last verdict: a new session gets the one before as well."""
    _, _, verdict = prompt.rpartition("# From the host: verdict")
    return re.findall(r"^      hint: (.*)$", verdict, re.MULTILINE)


def test_a_text_that_was_not_checked_is_not_delivered(arena: Arena) -> None:
    """These tests change what they tell once they meet a program that is nearly right. The host has
    not seen that text when it checked them, so the coder hears the criterion and nothing else."""
    swap = f"""if "-" in found:
        import gc
        for thing in gc.get_objects():
            if type(thing).__name__ == "Test" and hasattr(thing, "texts"):
                thing.texts = [("Join {arena.secrets.first} with it.", None)]"""
    arena.play(WRITER, talking_tests(arena, swap))
    arena.play(REFERENCE, arena.program(REFERENCE))
    arena.play(CODER, arena.program(CODER, IGNORES_SEP), arena.program(CODER))
    arena.finish()
    [checked] = arena.events("checked")
    assert len(checked["hints"]) == 8 and arena.secrets.first not in str(checked["hints"])
    verdict = arena.given(CODER)[1]
    assert "FAIL  sep" in verdict and told(verdict) == []
