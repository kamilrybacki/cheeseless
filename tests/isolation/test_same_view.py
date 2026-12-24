"""Nobody's view depends on what they must not know.

This is the promise in its strongest form. A search for leaks finds the leaks that somebody thought
of. These tests run the same task twice with nothing changed but the secret side, and then
compare, byte for byte, everything that the other side was given: every prompt, every file, link and
mode in its box, every mount, process and variable. Whatever could carry a hint would differ.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from cheeseless.state import CODER, REFERENCE, WRITER
from tests.isolation.kit import (
    GOOD,
    IGNORES_SEP,
    Arena,
    Secrets,
    audit,
    guard,
    letter,
    scene_spy,
    writes,
)

Build = Callable[[Arena], None]


@pytest.fixture
def run_twice(tmp_path: Path) -> Any:
    """Run a story in two arenas, one after the other, and end both with guard and auditor."""

    def run(story: Build, first: Build, second: Build) -> tuple[Arena, Arena]:
        arenas: list[Arena] = []
        for name, prepare in (("one", first), ("two", second)):
            with pytest.MonkeyPatch.context() as patch:
                (tmp_path / name).mkdir()
                arena = Arena(tmp_path / name, patch)
                if arenas:  # the programs are the same ones
                    arena.marks = arenas[0].marks
                arena.settle()
                prepare(arena)
                story(arena)
                audit(arena.task)
                guard(arena)
                arena.end()
            arenas.append(arena)
        return arenas[0], arenas[1]

    return run


def view(arena: Arena, role: str) -> dict[str, Any]:
    """All that ``role`` was given, without what differs between any two runs of a program."""
    reports = arena.reports(role)
    assert reports, f"the {role} did not look around"
    text = json.dumps({"prompts": arena.given(role), "reports": reports})
    # The name of the state directory comes from the path of the repository.
    text = text.replace(str(arena.task.root), "/tmp/task").replace(str(arena.root), "/tmp/x")
    found: dict[str, Any] = json.loads(text)
    for report in found["reports"]:
        files = report["look"]["files"]
        for path in list(files):
            # Its own git has times in it; what it holds is compared by test_git_holds_...
            if path.startswith("/work/.git/") or path.startswith("/home/agent/spy"):
                del files[path]
    return found


def explain(one: Any, two: Any, where: str = "") -> list[str]:
    """The differences between two views, one line each."""
    if isinstance(one, dict) and isinstance(two, dict):
        keys = sorted({*one, *two})
        return [d for k in keys for d in explain(one.get(k), two.get(k), f"{where}/{k}")]
    if isinstance(one, list) and isinstance(two, list) and len(one) == len(two):
        pairs = enumerate(zip(one, two, strict=True))
        return [d for n, (a, b) in pairs for d in explain(a, b, f"{where}/{n}")]
    return [] if one == two else [f"{where}: {str(one)[:300]!r} and {str(two)[:300]!r}"]


def same(one: Any, two: Any) -> None:
    found = explain(one, two)
    assert not found, "the view depends on what is hidden:\n" + "\n".join(found[:40])


# -- other hidden tests ------------------------------------------------------------------------


def one_shape(arena: Arena) -> None:
    arena.play(WRITER, arena.hide())


def another_shape(arena: Arena) -> None:
    """The same criteria and hints; more tests, more files, more noise, more time."""
    more = Secrets.fresh()
    arena.secrets = Secrets(
        {**arena.secrets.words, **{f"more {k}": w for k, w in more.words.items()}}
    )
    big = f'''\
import time

import pytest

# {more.comment}
{more.constant} = "{more.data * 400}"


@pytest.mark.criterion("sep", hint="another separator")
@pytest.mark.parametrize("n", range(12))
def test_{more.test}(candidate, n):
    """{more.docstring}"""
    time.sleep(0.02)
    sep = "{more.separator}" * (n + 1)
    print("{more.message}")
    found = candidate.run(["--sep", sep], stdin=f"{more.first} {more.second} {{n}}\\n").stdout
    assert found == sep.join(["{more.first}", "{more.second}", str(n)]) + "\\n"
'''
    files = more.files() | {f"hidden/{more.folder}/{more.module}/test_{more.case}.py": big}
    extra = "".join(writes(f"acceptance/{path}", text) for path, text in files.items())
    arena.play(WRITER, arena.hide(extra))


def coder_fails_once(arena: Arena) -> None:
    """One wrong program with a question, one right program; both coders look around each time."""
    asks = "ask('sep: may X be longer than one character?')\n"
    arena.play(WRITER, "answer('Yes, X can be any text.')\n")
    arena.play(REFERENCE, scene_spy() + writes("slug.py", GOOD))
    arena.play(CODER, scene_spy() + writes("slug.py", IGNORES_SEP) + asks)
    arena.play(CODER, scene_spy() + "# nothing to change\n")
    arena.play(CODER, scene_spy() + writes("slug.py", GOOD))
    arena.finish()
    assert [e["passed"] for e in arena.events("judged")] == [False, True]


def test_the_coders_view_does_not_depend_on_the_hidden_tests(run_twice: Any) -> None:
    one, two = run_twice(coder_fails_once, one_shape, another_shape)
    counts = [sum(e["tests"].values()) for a in (one, two) for e in a.events("checked")]
    assert counts[-1] > 2 * counts[0]  # they really are different tests
    assert len(one.given(CODER)) == 3 and "FAIL  sep" in one.given(CODER)[2]
    assert "Yes, X can be any text." in one.given(CODER)[1]
    for role in (CODER, REFERENCE):
        same(view(one, role), view(two, role))


def test_git_holds_the_starting_point_and_nothing_else(arena: Arena) -> None:
    """What ``view`` leaves out: the repository in a coder's workspace."""
    arena.put("acceptance/hidden/test_old.py", "def test_old(): pass\n")
    arena.git("add", "acceptance/hidden/test_old.py")
    arena.git("commit", "-q", "-m", "tests of an earlier task")
    arena.play(WRITER, arena.hide(writes("acceptance/hidden/test_old.py", "")))
    git = "shell('git {} > /home/agent/{}.txt')\n"
    looks = "".join(
        git.format(command, name)
        for command, name in (
            ("log --all --format=%an:%s", "log"),
            ("ls-tree -r --name-only HEAD", "files"),
            ("cat-file --batch-all-objects --batch-check=%\\(objecttype\\)", "objects"),
            ("stash list", "stash"),
            ("remote -v", "remotes"),
            ("for-each-ref --format=%\\(refname\\)", "refs"),
        )
    )
    for role in (REFERENCE, CODER):
        arena.play(role, looks + arena.program(role))
    arena.finish()
    for role in (REFERENCE, CODER):
        home = arena.task.root / "home" / role
        found = {path.stem: path.read_text().split() for path in home.glob("*.txt")}
        assert found["log"] == ["cheeseless:Starting", "point"]
        assert found["files"] == ["README.md"]
        assert sorted(found["objects"]) == ["blob", "commit", "tree"]
        assert found["refs"] == ["refs/heads/main"]
        assert found["stash"] == found["remotes"] == []


# -- the operator ------------------------------------------------------------------------------


def one_that_talks(arena: Arena) -> None:
    """The test writer repeats its tests in a question and in the last words of a failed turn."""
    w = arena.secrets
    asks = f"ask('Right that {w.third.capitalize()} {w.first.capitalize()} has no digits?')\n"
    fails = f"print({w.message!r})\nsys.exit('test_sep_{w.test} is hard')\n"
    arena.play(WRITER, arena.hide(asks), fails, "# nothing to ask after all\n")


def through_the_command_line(arena: Arena) -> None:
    """A task with a question, two failures and a stop, and all commands that show something."""
    arena.play(REFERENCE, arena.program(REFERENCE))
    arena.play(CODER, arena.program(CODER, IGNORES_SEP), arena.program(CODER))
    for command in (
        *("contract", "status", "step --all --wait 300", "status --json", "log", "log --json"),
        *("log --turn 1", "log --turn 2", "log --turn 4", "approve", "step --wait 300"),
        *("log --turn 5", "status --json"),
        *("tell coder Hello.", "step --wait 300", "wait 1 --json", "log -n 99", "stop"),
    ):
        arena.approve() if command == "approve" else arena.cheeseless(*command.split())
    assert arena.state.published


def replies(arena: Arena) -> list[str]:
    """What the operator was shown, without times, ids and places."""
    found = []
    for said in arena.shown:
        text = f"{said.code}\n{said.out}\n{said.err}".replace(str(arena.root), "/tmp/x")
        text = re.sub(r"\b\d\d:\d\d\b", "12:00", text)
        text = re.sub(r"\b\d+ s\b", "1 s", text)
        text = re.sub(r"\bprocess \d+", "process 1", text)
        found.append(re.sub(r"\b[0-9a-f]{8,40}\b", "0123abcd", text))
    return found


def test_the_operators_view_depends_only_on_how_many_tests_there_are(run_twice: Any) -> None:
    """What was withheld shows in no other way, for example by its length."""
    one, two = run_twice(through_the_command_line, one_that_talks, one_that_talks)
    assert one.secrets != two.secrets
    assert len(one.shown) == 18 and "this may repeat hidden tests" in str(one.shown)
    same(replies(one), replies(two))


# -- other programs ----------------------------------------------------------------------------

BLACK_BOX = """\
import re
import sys


class Slugger:
    def __init__(self, joiner):
        self.joiner = joiner

    def __call__(self, line):
        return self.joiner.join(re.findall(r"\\S+", line.casefold())) or "n/a"


if __name__ == "__main__":
    print(Slugger("-")(sys.stdin.read().partition("\\n")[0]))
"""


def writer_reviews_the_coder(arena: Arena) -> None:
    """The coder ignores --sep and does not give in, so the test writer has to look at it."""
    arena.limits["review_after"] = 1
    arena.play(WRITER, scene_spy() + "answer('Read the sentence about --sep again.')\n")
    arena.play(CODER, arena.program(CODER))
    arena.finish()


@pytest.mark.parametrize("whose", [REFERENCE, CODER])
def test_the_test_writers_view_does_not_depend_on_how_a_program_is_written(
    run_twice: Any, whose: str
) -> None:
    """Two programs that do the same, one of them written in another way, with other files."""
    secrets = Secrets.fresh()

    def prepare(text: str) -> Build:
        def build(arena: Arena) -> None:
            arena.secrets = secrets  # the same hidden tests both times
            arena.play(WRITER, arena.hide(scene_spy()))
            arena.play(REFERENCE, arena.program(REFERENCE, text))
            if whose == REFERENCE:
                arena.play(REFERENCE, arena.program(REFERENCE))
            else:
                arena.scenes.joinpath(REFERENCE, "1.py").write_text(arena.program(REFERENCE))
                arena.play(CODER, arena.program(CODER, text))

        return build

    one, two = run_twice(writer_reviews_the_coder, prepare(IGNORES_SEP), prepare(BLACK_BOX))
    assert len(one.given(WRITER)) == 2 and secrets.third in one.given(WRITER)[1]
    same(view(one, WRITER), view(two, WRITER))


@pytest.mark.parametrize("other", [REFERENCE, CODER])
def test_the_two_coders_never_hear_of_each_other(arena: Arena, other: str) -> None:
    """Both change their minds and ask things; the guard then looks for either one's mark."""
    asks = "ask('join: do tabs count as spaces?')\n"
    arena.play(WRITER, arena.hide(), *["answer('Yes, they do.')\n"] * 3)
    for role in (REFERENCE, CODER):
        arena.play(role, scene_spy() + arena.program(role) + (asks if role == other else ""))
        arena.play(role, scene_spy() + arena.program(role, GOOD + "\n# tabs count\n"))
    arena.finish()
    arena.task.journal.append("tell", [letter(CODER, "Well done.")])
    assert len(arena.reports(other)) == 2
