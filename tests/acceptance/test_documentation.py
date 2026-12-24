"""The documentation and the acceptance tests say the same."""

from __future__ import annotations

import ast
import re
import shutil
from pathlib import Path

import pytest

from cheeseless.config import SandboxConfig
from cheeseless.contract import Contract, Criterion
from cheeseless.suite import run_suite

HERE = Path(__file__).parent
ROOT = HERE.parents[1]
NODE = shutil.which("node")


def marked(name: str) -> set[str]:
    """The texts of all ``@promise(...)`` or ``@trick(...)`` in this directory."""
    found = set()
    for path in HERE.glob("test_*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            for mark in getattr(node, "decorator_list", ()):
                if isinstance(mark, ast.Call) and getattr(mark.func, "id", "") == name:
                    found.add(ast.literal_eval(mark.args[0]))
    return found


def section(text: str, title: str) -> str:
    """What stands under ``## title``."""
    _, _, rest = text.partition(f"\n## {title}\n")
    assert rest, f"no section {title!r}"
    return rest.split("\n## ")[0]


def test_every_promise_of_the_readme_has_a_test() -> None:
    readme = (ROOT / "README.md").read_text()
    steps = re.findall(r"^\d\. \*\*(.+?)\*\*", section(readme, "From a wish to a program"), re.M)
    promises = re.findall(r"^- \*\*(.+?)\*\*", section(readme, "What you can rely on"), re.M)
    assert len(steps) == 6 and len(promises) >= 5
    assert marked("promise") == {*steps, *promises}


def test_every_trick_has_a_test() -> None:
    gaming = (ROOT / "docs" / "gaming.md").read_text()
    tricks = section(gaming, "The tricks, and what happens to them here")
    names = re.findall(r"^### (.+)$", tricks, re.M)
    assert len(names) >= 9
    assert marked("trick") == set(names)
    for text in tricks.split("\n### ")[1:]:  # each one says what happens to it here
        assert "\n**Here** " in text, text.splitlines()[0]


@pytest.mark.parametrize(
    "path", ["README.md", *sorted(p.name for p in (ROOT / "docs").glob("*.md"))]
)
def test_no_diagrams_made_of_letters(path: str) -> None:
    place = ROOT / path if path == "README.md" else ROOT / "docs" / path
    drawn = [line for line in place.read_text().splitlines() if re.search("[─│┌┐└┘├┤┬┴┼▶▼]", line)]
    assert not drawn


GUIDE = ROOT / "src" / "cheeseless" / "guide.md"


@pytest.mark.parametrize(
    "path", [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md")), GUIDE], ids=lambda p: p.name
)
def test_code_is_not_wider_than_the_page(path: Path) -> None:
    """A phone shows even that in two lines. Then no comment can stand in a column of its own."""
    code = re.findall(r"^( *)```.*\n(.*?)^\1```", path.read_text(), re.MULTILINE | re.DOTALL)
    lines = [line for _, block in code for line in block.splitlines()]
    log = re.compile(r"\d\d:\d\d ")  # what cheeseless prints is shown as it is
    assert [x for x in lines if len(x) > 79 and not log.match(x) or re.search(r"\S {3,}#", x)] == []


# -- the examples ------------------------------------------------------------------------------

LINES = "import sys\nfor number, line in enumerate(sys.stdin, 1):\n    "
PROGRAMS = {  # and what the coder hears about each of them
    "right": (
        f"{LINES}if len(line.split()) != 3:\n"
        "        sys.exit(f'worklog: line {number}: the time is missing')\n",
        "",
    ),
    "crashes": (f"{LINES}day, project, time = line.split()\n", "It crashes on a broken line."),
    "says nothing": ("", "A line with a missing field is broken, too."),
}


def example(page: str, title: str, language: str) -> str:
    """The first code in ``language`` below that heading."""
    _, _, rest = (ROOT / "docs" / page).read_text().partition(f"# {title}\n")
    found = re.search(rf"^```{language}\n(.*?)^```", rest, re.MULTILINE | re.DOTALL)
    assert found, f"{page} has no {language} below {title!r}"
    return found[1]


def judged(place: Path, name: str, test: str, program: str, tests: tuple[str, ...] = ()) -> str:
    """What the coder hears when this test runs on this program, or "" if it passes."""
    for path, text in ((f"acceptance/hidden/{name}", test), ("project/worklog.py", program)):
        (place / path).parent.mkdir(parents=True, exist_ok=True)
        (place / path).write_text(text)
    contract = Contract(
        "report", "", (Criterion("bad-line", ""),), ("python3", "worklog.py"), tests=tests
    )
    settings = SandboxConfig()
    if tests and NODE and not Path(NODE).resolve().is_relative_to("/usr"):
        home = Path(NODE).resolve().parents[1]
        settings = SandboxConfig((str(home),), (str(home / "bin"),))
    folders = place / "acceptance", place / "project"
    report = run_suite(contract, *folders, settings, timeout=60, call_timeout=10)
    [result] = report.tests
    assert not report.errors and result.criterion == "bad-line" and result.hint
    return "" if result.passed else result.hint


@pytest.mark.parametrize("program", PROGRAMS)
@pytest.mark.parametrize(
    ("page", "title"),
    [("reference.md", "A test"), ("how-it-works.md", "What the coder hears")],
)
def test_the_test_in_the_documentation_says_what_it_should(
    tmp_path: Path, page: str, title: str, program: str
) -> None:
    test = example(page, title, "python")
    head = "" if "import pytest" in test else "import pytest\n\n"
    text, heard = PROGRAMS[program]
    assert judged(tmp_path, "test_worklog.py", head + test, text) == heard


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize("program", PROGRAMS)
def test_the_test_in_another_language_does_the_same(tmp_path: Path, program: str) -> None:
    title = "In another language"
    command = re.search(r"^tests: \[(.*)\]$", example("reference.md", title, "yaml"), re.M)
    assert command
    text, heard = PROGRAMS[program]
    said = judged(
        tmp_path,
        "worklog.test.js",
        example("reference.md", title, "js"),
        text,
        tuple(command[1].split(", ")),
    )
    assert said == (heard and "A line with a missing field is broken, too.")
