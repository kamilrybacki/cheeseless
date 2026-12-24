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
SUMS = "The sum of a shop covers all of its lines, wherever they are."
CASES = {"two days": ("2025-12-01;Old Mill;1\n2025-12-02;Old Mill;2.5\n", "Old Mill\t3.50\n")}
ODD = [("only spaces", "  \n"), ("no amount", "2025-12-01;Kiosk\n"), ("one word", "apricot\n")]

@pytest.mark.criterion("totals", hint="one shop on several days")
@pytest.mark.parametrize(("text", "total"), [
    pytest.param("2025-11-03;Grey Seal Books;41.90\n2025-11-07;Grey Seal Books;8.15\n", "50.05"),
    pytest.param("2025-11-04;Żabi Róg;1204.5\n", "1204.50", id="missing zero"),
    pytest.param("2025-10-01;Corner Shop;12.5\r\n", "12.50", id="windows"),
])
@pytest.mark.tell("One shop can have several lines.", when=lambda r: "Twin Oaks" in r.stdout)
@tell(SUMS)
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
TWICE = "Salt & Son"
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
    if TWICE in result.stdout:
        pytest.fail(TWICE)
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
    "a value that is a message, too": "Salt & Son is a shop as well.",
    "a value in a condition": "It is wrong when Twin Oaks is in the output.",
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
    "a text to tell": "One shop can have several lines.",
    "a text to tell in a constant": "The sum of a shop covers all of its lines, wherever they are.",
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
    assert len(quoted(everything, HIDDEN, PUBLIC)) > 40
    assert quoted(everything, HIDDEN, everything) == []


# -- examples that a test writer gives without a thought -----------------------------------------

LOG = """\
Reads lines `DATE PROJECT DURATION [NOTE]` and prints one line per project: its name, a tab and
the time as `HhMMm`. A duration is `90m`, `1h` or `1h30m`. A line without a field is reported on
stderr. `--round N` rounds up to a multiple of N minutes. Example: `2026-01-05 website 1h30m`.
"""
LINES = {
    "hidden/test_log.py": rb"""
BAD = ["2026-03-05 garden 1h75m", "2026-03-05 garden ninety", "05.03.2026 garden 1h",
       "2026-03-05 garden -15m"]

@pytest.mark.criterion("bad-line", hint="a duration that is none")
@pytest.mark.parametrize("line", BAD, ids=["minutes", "a word", "a German date", "a sign"])
def test_bad_line(candidate, line):
    assert "line 1: " in candidate.run(stdin=line).stderr

@pytest.mark.criterion("names")
def test_notes_are_ignored(candidate):
    line = entry(date="2026-03-02", id="client-7/kitchen", time="30m", reason="tiles laid at last")
    assert candidate.run(stdin=line).stdout == "client-7/kitchen\\t0h30m\\n"

@pytest.mark.criterion("order")
def test_ties(candidate):
    assert candidate.run(stdin="2026-03-02 zebra 1h\\n2026-03-02 apple 60m\\n").stdout == ORDERED
"""
}
EXAMPLES = {
    "a value out of a line": "A duration like 1h75m is not valid: minutes go up to 59.",
    "the same in quotes": "Minutes above 59, for example `1h75m`, make the line invalid.",
    "a negative value": "Negative durations such as -15m are errors.",
    "a date out of a line": "Something like 05.03.2026 is not an ISO date.",
    "a date with other dashes": "The line of 2026\u201103\u201105 is broken.",
    "a word out of a line, in quotes": 'If the duration is a word ("ninety"), the line is broken.',
    "a word in an item of a list": "Broken are:\n- a missing name\n- `ninety` as a duration",
    "words out of a text": "The note (`tiles laid`) is ignored.",
    "guillemets": "The name «apple» comes first.",
    "single quotes": "The name \u2018apple\u2019 comes first.",
    "bold": "The name **apple** comes first.",
    "a list": "The order is:\n\n1. apple\n2. zebra",
    "code": "This name comes first:\n\n    apple\n",
    "data that is called id": "A name like client-7/kitchen has a slash in it.",
    "data that is called reason": "Everything after it, like tiles laid at last, is a note.",
}
RULES = {
    "a rule": "Minutes above 59 after an `h` make the line invalid; `90m` alone is fine.",
    "a rule about signs": "A duration never has a sign, and it is never a word.",
    "the spec's example": "`2026-01-05 website 1h30m` is a complete line; the note is optional.",
    "an example of its own": "`2030-01-01 painting 2h10m` with `--round 60` gives `3h00m`.",
    "a number": "100 minutes are printed as 1h40m.",
    "a list": "Errors are:\n\n- a missing name\n- a missing duration\n- a date that does not exist",
    "names": "Names are case-sensitive: `Web` and `web` are two projects.",
    "a hint": "It is a duration that is none.",
    "an id": "The date is not a German date.",
}


@pytest.mark.parametrize("text", EXAMPLES.values(), ids=EXAMPLES)
def test_an_example_that_is_a_test(text: str) -> None:
    assert quoted(text, LINES, LOG)


@pytest.mark.parametrize("text", RULES.values(), ids=RULES)
def test_what_it_could_say_instead(text: str) -> None:
    assert quoted(text, LINES, LOG) == []


def test_a_file_that_python_cannot_read_is_a_text() -> None:
    """The parser gives up with a MemoryError, which would end the work and look like our fault."""
    deep = f"DEEP = {'-' * 100_000}1\nNAME = 'Grey Seal'\n".encode()
    assert quoted("It is about Grey Seal.", {"hidden/test_x.py": deep}, "") == ["Grey Seal"]


# -- tests in other languages --------------------------------------------------------------------

OTHERS = {
    "hidden/slug.test.js": r"""
// The joined words are always written in lower case letters, don't forget.
const CASES = [['[sep] the text after --sep stands between them', ['--sep', '::'], 'buoy::nine']];
const LONG = `Grey Seal
Twin Oaks`; /* It's about how the many `words` of
a line have to be put together again. */
test("[join] it's one line for every shop's name", () => {
  const { stdout } = run([], "Quiet Harbour's Inn\n", 1_250_000);
  assert.equal(stdout, '\u017babi R\xf3g; \u{1F41F}'); assert.equal(total, 3.6450);
});
""",
    "hidden/run.sh": """
# Don't forget that several spaces between words count as one.
check '[join] several spaces count as one' 'low-tide-mark
exit code 0' <<'END' || exit 1
  Low   Tide Mark
# Copper Kettle
END
[ "$(candidate --sep + <<< "Penny Lane")" = penny+lane ] && echo "ok 1 - [sep] a plus" # done
""",
    "hidden/slug_test.go": """
func TestSlugJoin(t *testing.T) { // Every word of the line is joined with the next.
	for _, c := range []struct{ name, in, want string }{
		{"[sep] another separator", `Rusty Anchor`, "rusty_anchor"},
""",
    "hidden/slug.t": """
is(slug("Salt Cellar\\n"), "salt-cellar\\n", '[join] two words'); # Nothing else is printed by it.
""",
}
COPIED = {
    "a name in a table": "It has to give buoy::nine.",
    "the second line of a string": "Twin Oaks is on the second line.",
    "both lines": "Take Grey Seal\nTwin Oaks as the input.",
    "a string with an apostrophe": "Quiet Harbour's Inn is one name.",
    "a character by its number": "\u017babi R\u00f3g; \U0001f41f is what comes out.",
    "a number": "Use 3.6450 for it.",
    "a number as written": "It takes 1_250_000 of them.",
    "a number as read": "It takes 1250000 of them.",
    "a here-document": "Low Tide Mark has three words.",
    "what is no comment there": "The line `# Copper Kettle` counts.",
    "the first line of a text": "It gives low-tide-mark here.",
    "a word without quotes": "It gives penny+lane here.",
    "a string in a command": "Penny Lane is an example.",
    "a raw string": "Rusty Anchor is an example.",
    "the name of a function": "TestSlugJoin is about that.",
    "an argument": "It gives salt-cellar here.",
}
PUBLIC_WORDS = {
    "a comment": "The joined words are always written in lower case letters, don't forget.",
    "a comment of several lines": "It's about how the many words of a line have to be put",
    "a comment in a shell": "Don't forget that several spaces between words count as one.",
    "a comment behind code": "Every word of the line is joined with the next.",
    "one in Perl": "Nothing else is printed by it.",
    "a name": "the text after --sep stands between them",
    "a name with apostrophes": "it's one line for every shop's name",
    "a name in a shell": "several spaces count as one",
    "a name in what a shell prints": "a plus",
    "a name in Go": "another separator",
}


def leaks(text: str, *named: str) -> list[str]:
    files = {path: content.encode() for path, content in OTHERS.items()}
    return quoted(text, files, "Words are joined with a dash, or with --sep.", named=named)


@pytest.mark.parametrize("text", COPIED.values(), ids=COPIED)
def test_a_copy_from_a_file_in_another_language(text: str) -> None:
    assert leaks(text, "join", "sep")


@pytest.mark.parametrize("text", PUBLIC_WORDS.values(), ids=PUBLIC_WORDS)
def test_what_is_said_about_tests_in_another_language(text: str) -> None:
    assert leaks(text, "join", "sep") == []


def test_only_the_name_of_a_test_is_public() -> None:
    """A name that is made of an input, as in a table of cases, gives that input away."""
    text = "test.each([['Grey Seal']])('[sep] %s', (line) => run([], line))"
    for name in ("cases.test.js", "cases.test.py", "cases.json", "cases.txt"):
        files = {f"hidden/{name}": text.encode()}
        assert quoted("Grey Seal", files, "", named=["sep"]) == ["Grey Seal"]
    # Elsewhere brackets mean nothing: this may well be the input of a test.
    settings = {"hidden/test_x.py": b'RUN = "[sep] Grey Seal=1"'}
    for named in ([], ["join"]):
        assert quoted("The section [sep] Grey Seal=1 counts.", settings, "", named=named)


def test_a_megabyte_of_data_is_read_to_its_end_in_a_moment() -> None:
    """Every hint is checked on its own, so what takes seconds here takes minutes in all."""
    lines = [f"2025-12-01;Shop number {number};{number % 1000}.50" for number in range(27_000)]
    data = "\n".join([*lines, "2025-12-31;The Last Shop;1.00\n"]).encode()
    assert 900_000 < len(data) < 1_000_000
    begun = time.process_time()
    assert quoted("The Last Shop counts as well.", {"hidden/year.csv": data}, PUBLIC)
    assert time.process_time() - begun < 2
