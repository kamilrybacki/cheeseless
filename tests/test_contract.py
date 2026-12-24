"""The contract keeps what its author wrote, and every message says where and what to write."""

from __future__ import annotations

import re
import time
from importlib.resources import files
from textwrap import dedent

import pytest

from cheeseless.contract import MAX_CONTRACT_CHARS, Contract, ContractError, Criterion, parse

SPEC = "# toy\n\nReads stdin, writes stdout.\n"
GOOD = """\
task: toy
run: [python3, -m, toy]
criteria:
  - id: lower
    description: Lowercases every line.
"""


def good(old: str = "", new: str = "", more: str = "") -> str:
    """The contract above with one change, or with more at the end."""
    assert old in GOOD
    return (GOOD.replace(old, new) if old else GOOD) + more


def problems(criteria_yaml: str, spec: str = SPEC) -> list[str]:
    with pytest.raises(ContractError) as caught:
        parse(criteria_yaml, spec)
    assert str(caught.value) == "; ".join(caught.value.problems)
    return caught.value.problems


# -- what is accepted ----------------------------------------------------------------------


def test_everything_a_contract_can_say() -> None:
    text = r"""
        task: csv-stats
        build:
          - [npm, ci]
          - [npm, run, build]
        run: [node, dist/main.js]
        tests: [node, --test, --test-reporter=tap]
        env: {TZ: UTC, _lower1: x}
        criteria:
          - id: totals
            description: >-
              Prints one line
              per column.
            examples:
              - input: |
                  a,b
                  1,2
                expected_output: "a 1\n"
          - id: help
            description: --help prints the usage.
            regression: true
    """
    contract = parse(dedent(text), SPEC)
    assert contract == Contract(
        task="csv-stats",
        spec=SPEC,
        criteria=(
            Criterion("totals", "Prints one line per column.", (("a,b\n1,2\n", "a 1\n"),)),
            Criterion("help", "--help prints the usage.", regression=True),
        ),
        run=("node", "dist/main.js"),
        build=(("npm", "ci"), ("npm", "run", "build")),
        env={"TZ": "UTC", "_lower1": "x"},
        tests=("node", "--test", "--test-reporter=tap"),
    )
    assert contract.commands == (*contract.build, contract.run, contract.tests)
    assert contract.ids == ("totals", "help")
    assert contract.describe("totals") == "Prints one line per column."
    assert contract.describe("nothing") == ""


OLD_SAMPLES = {
    "tests/toy.py": """
        task: toy
        run: [python3, -m, toy]
        env:
          PYTHONPATH: src
        criteria:
          - id: normalize
            description: The normalize command lowercases lines and collapses whitespace.
          - id: score
            description: The score command orders words by length, longest first.
    """,
    "demo/author_demo.py": """
        task: toy
        run: [python3, -m, toy]
        env:
          PYTHONPATH: src
        criteria:
          - id: score
            description: >-
              The score command prints words longest first; words of equal length keep
              their input order.
    """,
    "docs/toolchains.md": """
        task: uv-project
        build: [["uv", "sync", "--offline", "--frozen", "--no-editable"]]
        run: [".venv/bin/python", "-m", "pkg.entry"]
        criteria: [{id: a.b_c-1, description: d, examples: []}]
    """,
}


@pytest.mark.parametrize("source", OLD_SAMPLES)
def test_samples_of_the_first_version_still_work(source: str) -> None:
    contract = parse(dedent(OLD_SAMPLES[source]), SPEC)
    assert contract.task and contract.run and contract.criteria


def test_the_sample_in_the_guide_works() -> None:
    guide = files("cheeseless").joinpath("guide.md").read_text(encoding="utf-8")
    samples = re.findall(r"^```yaml\n(.*?)^```", guide, re.DOTALL | re.MULTILINE)
    assert samples
    for sample in samples:
        parse(sample, SPEC)


def test_what_is_optional_can_be_missing_or_empty() -> None:
    contract = parse(good(), SPEC)
    assert (contract.build, contract.env) == ((), {})
    assert contract.criteria == (Criterion("lower", "Lowercases every line."),)
    assert parse(good(more="    examples:\nbuild:\ntests:\nenv:\n"), SPEC) == contract
    assert contract.tests == () and contract.commands == (contract.run,)


# -- YAML does not get to change it --------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        *("12:30", "007", "1.10", "1_000", "0x1F", "1.0e+3", "2024-01-01", "+1", ".5", ".nan"),
        *("yes", "no", "On", "True", "null", "~", "<<", "="),
    ],
)
def test_a_value_is_the_text_that_was_written(text: str) -> None:
    """The usual rules of YAML turn 12:30 into 750 and 007 into 7: wrong examples, silently."""
    examples = f"    examples: [{{input: {text}, expected_output: {text}}}]\n"
    contract = parse(good("toy]", f"{text}]", f"{examples}env: {{VALUE: {text}}}\n"), SPEC)
    assert contract.criteria[0].examples == ((text, text),)
    assert contract.run == ("python3", "-m", text)
    assert contract.env == {"VALUE": text}


@pytest.mark.parametrize("name", ["1", "2024", "no", "on", "2024-01-01", "1.0", "null", "0x1f"])
def test_names_can_look_like_something_else(name: str) -> None:
    text = f"task: {name}\nrun: [x]\ncriteria: [{{id: {name}, description: 5}}]\n"
    contract = parse(text, SPEC)
    assert (contract.task, contract.ids) == (name, (name,))
    assert contract.describe(name) == "5"


def test_nothing_is_an_empty_text() -> None:
    more = "    examples: [{input: , expected_output: ''}]\nenv: {EMPTY: }\n"
    contract = parse(good(more=more), SPEC)
    assert contract.criteria[0].examples == (("", ""),)
    assert contract.env == {"EMPTY": ""}


@pytest.mark.parametrize(
    ("written", "meant"),
    [("true", True), ("True", True), ("yes", True), ("on", True), ("false", False), ("NO", False)],
)
def test_regression_is_the_one_yes_or_no(written: str, meant: bool) -> None:
    contract = parse(good(more=f"    regression: {written}\n"), SPEC)
    assert contract.criteria[0].regression is meant


def test_anchors_work_and_tags_do_nothing() -> None:
    contract = parse(good("[python3", "&start [!!python/none python3", "build: [*start]\n"), SPEC)
    assert contract.build == (contract.run,) == (("python3", "-m", "toy"),)


# -- what is refused, and how it is said ---------------------------------------------------

NAME = "use up to 64 lowercase letters, digits and '-', such as"
RUN = 'must be one command as a list of texts, such as ["python3", "-m", "app"]'
BUILD = (
    "build must be a list of commands, each a list of texts, such as "
    '[["npm", "ci"], ["npm", "run", "build"]]'
)
CRITERIA = "criteria must be a list of '- id: ...', each with a 'description: ...'"
MERGE = "and only one of them can count: merge them"
EMPTY = "the file is missing or empty: it needs task, run and criteria"
KEYS = "it needs the keys task, run and criteria"
SAY = "say what the program has to do"

THE_FILE = [
    ("", EMPTY),
    ("# only a comment\n", EMPTY),
    ("- task: toy\n", f"the file is a list: {KEYS}"),
    ("hello", f"the file is 'hello': {KEYS}"),
    (
        good(more="limits: {}\nowner: me\n"),
        "the file has unknown keys: 'limits', 'owner' "
        "(known: task, run, build, tests, env, criteria)",
    ),
    # YAML would keep only the last of two keys with one name, and drop criteria silently.
    (
        good(more="criteria:\n  - id: more\n    description: d\n"),
        f"line 6: 'criteria' is already on line 3, {MERGE}",
    ),
    (good(more="    description: d\n"), f"line 6: 'description' is already on line 5, {MERGE}"),
    # An emoji as JSON writes it. A program cannot be started with one half of it.
    (
        good("Lowercases every line.", r'"\ud83d\ude00"'),
        r"line 5: \ud83d is only half of a character: write the character itself",
    ),
]
NOT_YAML = [
    (good("Low", "It does: low"), "line 5", "mapping values are not allowed here"),
    (good(more="\tx: 1\n"), "line 6", r"found character '\t' that cannot start any token"),
    (good(more="---\nx: 1\n"), "line 6", "but found another document"),
    (good(more="? [a]\n: b\n"), "line 6", "found unhashable key"),
    (good("Lowercases every line.", '"\\U00110000"'), "", "chr() arg not in range(0x110000)"),
    (good(more="x: \0"), "", "unacceptable character #x0000: special characters are not allowed"),
    ("- " * 3000, "", "maximum recursion depth exceeded"),
]
TASK_AND_COMMANDS = [
    (good("task: toy\n"), f"task is missing: {NAME} 'csv-export'"),
    (good("task: toy", "task:"), f"task is empty: {NAME} 'csv-export'"),
    (good("task: toy", "task: [toy]"), f"task is a list: {NAME} 'csv-export'"),
    (good("task: toy", f"task: {'a' * 65}"), f"task is '{'a' * 60}': {NAME} 'csv-export'"),
    (good("run: [python3, -m, toy]\n"), f"run {RUN}"),
    *(
        (good("[python3, -m, toy]", run), f"run {RUN}")
        for run in ("python3 -m toy", "[]", "[[python3]]", "['', x]", "{a: b}")
    ),
    (
        good("toy]", r'"a\0b"]'),
        "run has a NUL character, which a command cannot carry: remove it",
    ),
    *((good(more=f"build: {b}\n"), BUILD) for b in ("make", "[make, all]", "{make: all}")),
    (good(more="build: [[make], []]\n"), f"build[1] {RUN}"),
    (good(more="tests: npm test\n"), f"tests {RUN}"),
    (good(more="tests: [[npm, test]]\n"), f"tests {RUN}"),
    (good(more="env: [A=1]\n"), "env must be a mapping of names and texts, such as {TZ: UTC}"),
    (good(more="env: {PATH: /evil}\n"), "env: PATH is set by the box: remove it"),
    (
        good(more="env: {A-B: x}\n"),
        "env: 'A-B' is no variable name: use letters, digits and '_'",
    ),
    (good(more="env: {A: [x]}\n"), "env: A must be a text without NUL characters"),
    (good(more='env: {A: "\\0"}\n'), "env: A must be a text without NUL characters"),
]
THE_CRITERIA = [
    (GOOD.partition("criteria")[0], CRITERIA),
    (GOOD.partition("criteria")[0] + "criteria: {lower: does this}\n", CRITERIA),
    (good(more="  - done\n"), "criteria[1] is 'done': write '- id: ...' and 'description: ...'"),
    (good("lower", "Lower It"), f"criteria[0]: id is 'Lower It': {NAME} 'bad-row'"),
    (good(more="  - description: d\n"), f"criteria[1]: id is missing: {NAME} 'bad-row'"),
    (good(more="  - id: x\n"), f"criteria[1] (x): description is missing: {SAY}"),
    (good("Lowercases every line.", "[a]"), f"criteria[0] (lower): description is a list: {SAY}"),
    (good("Lowercases every line.", "' '"), f"criteria[0] (lower): description is ' ': {SAY}"),
    (good(more="    regression: maybe\n"), "criteria[0] (lower): regression must be true or false"),
    (
        good(more="    tests: [t]\n"),
        "criteria[0] (lower) has unknown keys: 'tests' "
        "(known: id, description, examples, regression)",
    ),
    (
        good(more="  - id: lower\n    description: d\n"),
        "criteria[1]: the id 'lower' is taken by criteria[0]: use another one",
    ),
    *(
        (
            good(more=f"    examples: {examples}\n"),
            f"criteria[0] (lower): examples[{index}] must be the two texts 'input' and "
            "'expected_output'",
        )
        for index, examples in (
            (0, "[{input: a, output: b}]"),
            (0, "[{input: {args: [a]}, expected_output: b}]"),
            (0, "[{input: a, expected_output: b, note: c}]"),
            (0, "text"),
            (1, "[{input: a, expected_output: b}, {input: a}]"),
        )
    ),
]


@pytest.mark.parametrize(("text", "expected"), [*THE_FILE, *TASK_AND_COMMANDS, *THE_CRITERIA])
def test_a_problem_names_the_place_and_the_way_out(text: str, expected: str) -> None:
    assert problems(text) == [f"criteria.yaml: {expected}"]


@pytest.mark.parametrize(("text", "line", "what"), NOT_YAML)
def test_a_file_that_is_not_yaml(text: str, line: str, what: str) -> None:
    where = f"criteria.yaml: {line}: " if line else "criteria.yaml: "
    way_out = "If that is inside a text, put the text in quotes"
    assert problems(text) == [f"{where}this is not valid YAML: {what}. {way_out}"]


@pytest.mark.parametrize(
    "name", ["CSV Export", "ż", "../up", "a/b", "-x", ".x", "a..b", "v1.", "x.lock", "a b"]
)
def test_a_task_can_name_a_directory_and_a_branch(name: str) -> None:
    [problem] = problems(good("task: toy", f"task: '{name}'"))
    assert problem == f"criteria.yaml: task is {name!r}: {NAME} 'csv-export'"


def test_everything_that_is_wrong_is_said_at_once() -> None:
    text = """
        task: Bad Name
        run: python3 app.py
        env: {HOME: /x}
        owner: me
        criteria:
          - name: first
          - id: ok
            description: d
            examples: [1]
    """
    assert problems(dedent(text), spec=" \n") == [
        "spec.md is missing or empty: write down what the program does",
        "criteria.yaml: the file has unknown keys: 'owner' "
        "(known: task, run, build, tests, env, criteria)",
        f"criteria.yaml: task is 'Bad Name': {NAME} 'csv-export'",
        f"criteria.yaml: run {RUN}",
        "criteria.yaml: env: HOME is set by the box: remove it",
        f"criteria.yaml: criteria[0]: id is missing: {NAME} 'bad-row'",
        f"criteria.yaml: criteria[0]: description is missing: {SAY}",
        "criteria.yaml: criteria[0] has unknown keys: 'name' "
        "(known: id, description, examples, regression)",
        "criteria.yaml: criteria[1] (ok): examples[0] must be the two texts 'input' and "
        "'expected_output'",
    ]


def test_a_missing_spec_is_said_when_the_rest_is_fine() -> None:
    assert problems(GOOD, "") == ["spec.md is missing or empty: write down what the program does"]


# -- a contract that is meant to hurt ------------------------------------------------------


def test_a_huge_contract_is_refused_before_it_is_read() -> None:
    text = "[" * 5_000_000
    begun = time.monotonic()
    assert problems(text) == [
        f"spec.md and criteria.yaml have {len(text) + len(SPEC)} characters together, and the "
        f"limit is {MAX_CONTRACT_CHARS}: shorten them"
    ]
    assert time.monotonic() - begun < 1


@pytest.mark.parametrize(
    "use", ["task: *f", "run: *f", "env: {A: *f}", "criteria: *f", "criteria: [{id: *f}]"]
)
def test_a_few_lines_do_not_grow_into_a_huge_message(use: str) -> None:
    """Every line holds the one before nine times: written out, the last is 59 049 texts."""
    lines = ["a: &a [x]"]
    for before, name in ("ab", "bc", "cd", "de", "ef"):
        lines.append(f"{name}: &{name} [{', '.join([f'*{before}'] * 9)}]")
    assert sum(map(len, problems("\n".join([*lines, use])))) < 5000


@pytest.mark.parametrize("line", ["x: y\n", "  - x\n", "k{}: v\n"])
def test_thousands_of_problems_are_cut_short(line: str) -> None:
    found = problems(good(more="".join(line.format(number) for number in range(3000))))
    assert len(found) <= 26
    assert sum(map(len, found)) < 5000
