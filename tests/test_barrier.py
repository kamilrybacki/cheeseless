"""The one check between hidden tests and what a coder reads, on texts as people write them.

Two errors count: a copy that gets through, and ordinary words that are sent back. ``WRONG`` names
the cases that go wrong today, and why; one that is repaired has to leave that list.
"""

from __future__ import annotations

import time
from collections.abc import Mapping

import pytest

from cheeseless.barrier import quoted

TESTS = r'''
"""Totals per shop, checked by hand."""
import pytest
from helpers import LATIN_1, broken, check, rows

TABS = "a name with a tab in it"
CASES = {"two days": ("2025-12-01;Old Mill;1\n2025-12-02;Old Mill;2.5\n", "Old Mill\t3.50\n")}
ODD = [("only spaces", "  \n"), ("no amount", "2025-12-01;Kiosk\n"), ("one word", "apricot\n")]

@pytest.mark.criterion("totals", hint="one shop on several days")
@pytest.mark.parametrize(("text", "total"), [
    pytest.param("2025-11-03;Grey Seal Books;41.90\n2025-11-07;Grey Seal Books;8.15\n", "50.05"),
    pytest.param("2025-11-04;Żabi Róg;1204.5\n", "1204.50", id="missing zero"),
    pytest.param("2025-10-01;Corner Shop;12.5\r\n", "12.50", id="windows"),
])
def test_adds_up_by_shop(candidate, text, total):
    result = candidate.run(["--since", "2025-09-30"], stdin=text)
    assert result.stdout.endswith(f"\t{total}\n"), "the sum is not in the last column"

@pytest.mark.criterion("totals", hint=TABS)
@pytest.mark.parametrize(("text", "expected"), CASES.values(), ids=CASES)
def test_whole_output(candidate, text, expected):
    check(candidate, text, expected)
    check(candidate, LATIN_1, "rent\nKiosk 24\n")

@pytest.mark.criterion("empty-input")
@pytest.mark.parametrize("text", ["", "\n"], ids=["no input", "blank"])
def test_nothing_to_add_up(candidate, text):
    check(candidate, text, "nothing to report\n")

@rows("a line that is no entry")
@pytest.mark.parametrize(("kind", "line"), ODD, ids=[case[0] for case in ODD])
def test_reports_a_broken_line(candidate, kind, line):
    broken(candidate.run(stdin=line), 1)
'''
HELPERS = r'''
RATES = {"EUR/PLN": 4.2718, "USD/PLN": 3.6450}
YEAR, MANY, HEADER = 1999, 1_250_000, ("data", "sklep", "wartość")
LATIN_1 = b"2025-11-05;Caf\xe9 Rouge;3.00\n2025-11-06;Blue Door;1.00\n"
WINDOWS = "C:\\Temp\\nowy folder\\q4.csv"
WIDE = "Quarterly reimbursement for the travelling exhibition, second part of four"
ANSWERS = """no
yes
no
"""

def rows(hint):
    return pytest.mark.criterion("bad-line", hint=hint)

def check(candidate, text, expected):
    assert candidate.run(stdin=text).stdout.encode("utf-8") == expected.encode("utf-8")

def broken(result, *numbers):
    if not result.stderr:
        pytest.fail("the program printed nothing")
    for number in numbers:
        assert f"line {number}: three fields expected" in result.stderr
    assert "error:" not in result.stdout
'''
TEXTS = {
    "hidden/conftest.py": '@pytest.fixture\ndef order():\n    yield "Penny Lane Florist;88.40"\n',
    "hidden/helpers.py": HELPERS,
    "hidden/test_totals.py": TESTS,
    "hidden/test_draft.py": 'def test_draft(candidate:\n    shop = "Copper Kettle"\n',
    "hidden/data/december.csv": "kiosk;rent\n2025-12-30;Quiet Harbour Inn;88.40\n",
    "hidden/data/letter.txt": "Blue Elephant Street 9\n\nPay, of course, at the end of the week.\n",
    "hidden/data/orders.json": '{"to": "Ada Lovelace", "sum": 640.50, "Salt Cellar": 7}\n',
    "hidden/data/shops.yaml": "- name: Rusty Anchor\n  city: Hull\n",
}
HIDDEN = {path: text.encode() for path, text in TEXTS.items()}
PUBLIC = """\
Reads lines `DATE;SHOP;AMOUNT` and prints one line per shop: its name, a tab and the sum with two
decimals, the largest sum first. `2025-10-01;Corner Shop;12.5` gives `Corner Shop` and `12.50`.
A broken line is reported on stderr as `line N: REASON`; the exit code is then 1. `--since DATE`
leaves out what is older. Input and output are UTF-8.

run: [python3, expenses.py]
criteria: [{id: totals}, {id: bad-line}]
"""

COPIES = {
    "a wrapped line": "Take the line 2025-11-07;Grey Seal\nBooks;8.15, for one.",
    "a name": "Grey Seal Books is there twice, so add up both amounts.",
    "a value": "Suma to 50.05, a nie 50.",
    "output": "It has to print\n\n    rent\n    Kiosk 24\n\nand nothing else.",
    "output in quotes": r'It has to print "rent\nKiosk 24\n".',
    "output of plain words": "It has to print\n\n    no\n    yes\n    no\n",
    "a message": "The second one gives `line 2: three fields expected`.",
    "an argument": "It is about `--since 2025-09-30`.",
    "a rate as written": "Use 3.6450 for the dollar.",
    "a number as written": "It takes 1_250_000 lines.",
    "bytes": "The line 2025-11-06;Blue Door;1.00 is not the problem.",
    "a path": r"A name can look like C:\Temp\nowy folder\q4.csv.",
    "half a text": "It is the one for the travelling exhibition, second part, I think.",
    "a word in quotes": "The line `apricot` has one field.",
    "a word and its line end": r'The line "apricot\n" has one field.',
    "a value in a file with a mistake": "Copper Kettle is a shop as well.",
    "a value in a table with ids": "Old Mill is there twice, so add up both amounts.",
    "a cell": "Quiet Harbour Inn counts for December.",
    "a row of plain words": "The row kiosk;rent is a broken one.",
    "a line of a letter": "Blue Elephant Street 9 is an address, not a shop.",
    "a name in JSON": "Ada Lovelace paid for it.",
    "a number in JSON": "It was 640.50 in the end.",
    "a key in JSON": "Salt Cellar is a shop as well.",
    "a value after a colon": "Rusty Anchor is a shop as well.",
    "data that a fixture yields": "Penny Lane Florist ordered twice.",
    "a test": "See test_adds_up_by_shop[missing zero].",
    "a file": "It is all in test_totals.py.",
}
ORDINARY = {
    "a rule": "Add up all amounts of a shop, wherever its lines are in the file.",
    "the example in the spec": "Read `2025-10-01;Corner Shop;12.5` again: it gives 12.50.",
    "a longer number": "Round 350.05 and 50.051 like any other sum.",
    "a year": "Dates before 1999 count as well.",
    "a word that is a name": "Kiosk or bakery: every shop gets one line.",
    "a docstring": "These are the totals per shop, checked by hand.",
    "a hint": "one shop on several days",
    "a hint in a constant": "a name with a tab in it",
    "a hint given to a helper": "a line that is no entry",
    "an id": "A missing zero is no mistake: 12.5 means 12.50.",
    "an id in a list": "When there is no input, print nothing but that.",
    "an id that is a key": "One shop on two days is one line.",
    "a label in a table": "A line with only spaces in it is blank.",
    "the message of an assertion": "If the sum is not in the last column, nobody finds it.",
    "the message of a failure": "When the program printed nothing, that is a mistake.",
    "a colon": "That is an error: report the line and go on with the next one.",
    "an encoding": "Decode stdin as utf-8, whatever the locale is.",
    "a few plain words": "Spaces at the end of the line do not count.",
    "two words between commas": "The last line counts, of course, although nothing ends it.",
    "a new criterion": "criteria: [{id: totals}, {id: bad-line}, {id: empty-input}]",
    "a new rule": "Without any lines it prints `nothing to report`.",
    "a detail in Polish": "Pusty wiersz pomijasz, ale liczy się on do numeracji.",
    "an example in Polish": "Na przykład `2024-01-15;Piekarnia;3.2` daje 3.20.",
    "a word in Polish": "Jeśli wartość jest ujemna, odejmij ją od sumy.",
}
WRONG = {
    "a key in JSON": "only the values of a JSON file are read",
    "a value after a colon": "only semicolons, commas, bars and tabs separate fields",
    "data that a fixture yields": "a statement that is no call is taken for a docstring",
    "the message of a failure": "of all messages only those of assertions are left out",
    "two words between commas": "a field counts, however ordinary its words are",
    "a hint given to a helper": "known limit: only what is written after hint= is a hint",
    "a label in a table": "known limit: it looks like a value unless ids= names the table",
    "a new rule": "by design: loop.py asks the author once, and believes the answer",
}


def cases(table: Mapping[str, str]) -> list[object]:
    marks = {name: pytest.mark.xfail(strict=True, reason=why) for name, why in WRONG.items()}
    return [pytest.param(text, id=name, marks=marks.get(name, ())) for name, text in table.items()]


@pytest.mark.parametrize("text", cases(COPIES))
def test_a_copy_does_not_get_through(text: str) -> None:
    assert quoted(text, HIDDEN, PUBLIC)


@pytest.mark.parametrize("text", cases(ORDINARY))
def test_ordinary_words_are_not_sent_back(text: str) -> None:
    assert quoted(text, HIDDEN, PUBLIC) == []


def test_the_author_hears_which_values_to_replace() -> None:
    answer = "See test_whole_output: 2025-11-04;Żabi Róg;1204.5 gives 1204.50."
    found = {"test_whole_output", "2025-11-04;Żabi Róg;1204.5", "1204.50"}
    assert set(quoted(answer, HIDDEN, PUBLIC)) == found  # and not the parts of the line as well
    everything = "\n".join(TEXTS.values())
    assert len(set(quoted(everything, HIDDEN, PUBLIC))) == 5  # a few of them are enough
    assert len(set(quoted(everything, HIDDEN, PUBLIC, most=20))) == 20
    assert quoted(everything, HIDDEN, everything) == []


def test_a_megabyte_of_data_is_read_to_its_end_in_a_moment() -> None:
    """Every hint is checked on its own, so what takes seconds here takes minutes in all."""
    lines = [f"2025-12-01;Shop number {number};{number % 1000}.50" for number in range(27_000)]
    data = "\n".join([*lines, "2025-12-31;The Last Shop;1.00\n"]).encode()
    assert 900_000 < len(data) < 1_000_000
    begun = time.process_time()
    assert quoted("The Last Shop counts as well.", {"hidden/year.csv": data}, PUBLIC)
    assert time.process_time() - begun < 2
