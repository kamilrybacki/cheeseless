"""What the README promises, tried the way a user would: with the command, in a real repository.

Agents are scripted, everything else is real: the boxes, git, the processes and the replies. Every
step and every promise of the README has a test here, see ``test_documentation.py``.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

import pytest

from cheeseless.state import CODER, REFERENCE, WRITER
from tests.isolation.kit import GOOD, IGNORES_SEP, Arena, Said, Secrets, scene_spy, writes
from tests.test_operator import HOLD

promise = pytest.mark.promise
NEEDED = 3  # the exit code that says: somebody has to decide something


def go_on(arena: Arena, *more: str) -> Said:
    """Work until the operator is needed or the task is done."""
    return arena.cheeseless("step", "--all", "--wait", "300", *more)


def turns(arena: Arena) -> list[str]:
    return [event["role"] for event in arena.events("turn")]


@promise("You say what you want.")
@promise("The test writer writes tests")
@promise("The tests are tried.")
@promise("You approve.")
@promise("The coder writes the program.")
@promise("You get a branch")
def test_from_a_wish_to_a_program(arena: Arena) -> None:
    arena.play(WRITER, arena.hide())
    arena.play(REFERENCE, arena.program(REFERENCE))
    arena.play(CODER, arena.program(CODER, IGNORES_SEP), arena.program(CODER))
    checked = arena.cheeseless("contract")
    assert checked.code == 0 and "join" in checked.out and "sep" in checked.out

    said = go_on(arena)
    assert said.code == NEEDED and turns(arena) == [WRITER, REFERENCE]
    assert "4 tests for 2 criteria: join 2, sep 2." in said.out
    assert "the reference's program passes all tests, twice" in said.out

    assert arena.approve().code == 0
    done = go_on(arena)
    assert done.code == 0 and turns(arena) == [WRITER, REFERENCE, CODER, CODER]
    assert "cheeseless/slug" in done.out
    verdict = arena.given(CODER)[1]
    assert "FAIL  sep" in verdict and "ok    join" in verdict and "another separator" in verdict

    assert arena.git("log", "--format=%s", "main..cheeseless/slug").splitlines() == [
        "feat: slug",
        "test: accept slug",
    ]
    arena.git("stash", "push", "-q", "-u", "acceptance/contract")
    arena.git("merge", "-q", "cheeseless/slug")
    ran = subprocess.run(
        ["python3", "slug.py", "--sep", "+"],
        cwd=arena.repo,
        input="Three New Words\n",
        capture_output=True,
        text=True,
    )
    assert ran.stdout == "three+new+words\n"


@promise("The tests are out of reach.")
def test_nobody_but_the_test_writer_finds_a_test(arena: Arena, tmp_path: Path) -> None:
    """All three search their whole box for the same words, and read every file they can."""
    look = scene_spy("look()", f"search({arena.secrets.backwards!r})")
    arena.play(WRITER, arena.hide(look))
    for role in (REFERENCE, CODER):
        arena.play(role, look + arena.program(role))
    elsewhere = tmp_path / "elsewhere.git"
    subprocess.run(["git", "init", "-q", "--bare", elsewhere], check=True)
    arena.git("remote", "add", "origin", str(elsewhere))
    before = arena.git("rev-parse", "HEAD", "main")

    go_on(arena)
    arena.approve()
    assert go_on(arena).code == 0

    [finder] = arena.reports(WRITER)
    assert len(finder["search"]["finds"]) >= len(arena.secrets.all)  # it does find what is there
    for role in (REFERENCE, CODER):
        [report] = arena.reports(role)
        assert report["search"]["finds"] == []
        assert report["search"]["read"] > 300
    # The branch is local. Nothing was pushed, merged or checked out.
    refs = ["git", "for-each-ref"]
    assert subprocess.run(refs, cwd=elsewhere, capture_output=True, check=True).stdout == b""
    assert arena.git("rev-parse", "HEAD", "main") == before
    assert arena.git("status", "--porcelain") == "?? acceptance/"


WORTHLESS = {
    "they pass on the project as it is": (
        'assert candidate.run(["--sep", "_"], stdin="A b\\n").returncode != 17',
        "already passes before any work",
    ),
    "they pass for a program that does nothing": (
        'assert "Traceback" not in candidate.run(["--sep", "_"], stdin="A b\\n").stderr'
        ' or candidate.run(stdin="A\\n").returncode == 99',
        "passes for a program that does nothing at all",
    ),
    "they contradict the description": (
        'assert candidate.run(["--sep", "_"], stdin="A b\\n").stdout == "a-b\\n"',
        "The reference coder followed the spec on its own, and its program fails",
    ),
}


@promise("The tests mean something.")
@pytest.mark.parametrize("why", WORTHLESS)
def test_worthless_tests_do_not_get_through(arena: Arena, why: str) -> None:
    check, complaint = WORTHLESS[why]
    # In place of the honest tests of one criterion.
    worthless = "".join(
        f'@pytest.mark.criterion("sep")\ndef test_{n}(candidate):\n    {check}\n\n\n'
        for n in ("one", "two")
    )
    deep = f"acceptance/hidden/{arena.secrets.folder}/test_deeper_{arena.secrets.module}.py"
    honest = arena.secrets.files()[deep.removeprefix("acceptance/")]
    arena.play(WRITER, arena.hide(writes(deep, f"import pytest\n\n\n{worthless}")))
    arena.play(WRITER, writes(deep, honest))
    arena.play(REFERENCE, arena.program(REFERENCE))
    arena.play(CODER, arena.program(CODER))
    if why == "they pass for a program that does nothing":  # and fail on the project as it is
        arena.put("slug.py", "raise SystemExit('not yet')\n")
        arena.git("add", "slug.py")
        arena.git("commit", "-q", "-m", "a beginning")
    said = go_on(arena)
    assert said.code == NEEDED and "approve" in said.out
    assert complaint in arena.given(WRITER)[1]
    assert CODER not in turns(arena) and turns(arena).count(WRITER) == 2


@promise("Nobody has to guess.")
def test_a_question_is_answered_before_anything_is_judged(arena: Arena) -> None:
    """The coder asks the test writer, and the test writer asks the user."""
    asks = "write('/outbox/question.md', 'sep: what if X is empty?')\n"
    arena.play(WRITER, arena.hide())
    arena.play(REFERENCE, arena.program(REFERENCE))
    arena.play(CODER, asks, arena.program(CODER))
    arena.play(WRITER, "ask('May the separator be empty? The spec does not say.')")
    arena.play(WRITER, "answer('An empty X joins the words without anything between them.')")
    go_on(arena)
    arena.approve()

    said = go_on(arena)
    assert said.code == NEEDED and "> May the separator be empty?" in said.out
    assert "sep: what if X is empty?" in arena.given(WRITER)[1]
    assert arena.events("judged") == []

    arena.cheeseless("tell", "test-writer", "Yes. Then the words stand next to each other.")
    assert go_on(arena).code == 0
    assert "Then the words stand next to each other." in arena.given(WRITER)[2]
    assert "An empty X joins the words" in arena.given(CODER)[1]
    assert turns(arena) == [WRITER, REFERENCE, CODER, WRITER, WRITER, CODER]


@promise("You decide.")
def test_the_coder_waits_for_your_approval_every_time(arena: Arena) -> None:
    arena.play(WRITER, arena.hide())
    arena.play(REFERENCE, arena.program(REFERENCE))
    arena.play(CODER, arena.program(CODER, IGNORES_SEP), arena.program(CODER))
    go_on(arena)
    for command in ("step", "step --all", "step --all --more", "wait 5"):
        assert arena.cheeseless(*command.split()).code == NEEDED
    assert arena.events("prepared")[-1]["role"] == REFERENCE  # nobody was started since

    arena.approve()
    assert arena.cheeseless("step", "--wait", "300").code in (0, NEEDED)
    assert turns(arena)[-1] == CODER and not arena.state.published
    # The user has an idea, and the tests change. The old approval does not cover them.
    one_more = arena.secrets.files() | {
        "hidden/test_more.py": 'import pytest\n\n\n@pytest.mark.criterion("join")\n'
        "def test_one_word(candidate):\n"
        '    assert candidate.run(stdin="Alone\\n").stdout == "alone\\n"\n'
    }
    arena.play(WRITER, "".join(writes(f"acceptance/{p}", text) for p, text in one_more.items()))
    arena.cheeseless("tell", "test-writer", "Please test a single word, too.")
    said = go_on(arena)
    assert said.code == NEEDED and "join 3, sep 2." in said.out
    assert turns(arena).count(CODER) == 1 and not arena.state.published

    arena.approve()
    assert go_on(arena).code == 0
    assert [event["by"] for event in arena.events("locked")] == ["Olga", "Olga"]


def until(found: Callable[[], object]) -> None:
    deadline = time.monotonic() + 60
    while not found():
        assert time.monotonic() < deadline
        time.sleep(0.05)


def processes(arena: Arena, word: str) -> list[int]:
    """Processes of this task whose command line has ``word`` in it."""
    found = []
    for place in Path("/proc").glob("[0-9]*"):
        try:
            line = (place / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
        except OSError:
            continue
        if word in line and str(arena.root) in line + _directory(place):
            found.append(int(place.name))
    return found


def _directory(place: Path) -> str:
    try:
        return os.readlink(place / "cwd")
    except OSError:
        return ""


@promise("You can walk away.")
@pytest.mark.parametrize("reboot", [False, True], ids=["the terminal closes", "a restart"])
def test_the_work_goes_on_where_it_was(arena: Arena, reboot: bool) -> None:
    arena.play(WRITER, arena.hide())
    arena.play(REFERENCE, HOLD + arena.program(REFERENCE), arena.program(REFERENCE))
    arena.play(CODER, arena.program(CODER))
    command = [sys.executable, "-P", "-m", "cheeseless", "step", "--all", "--wait", "300"]
    terminal = subprocess.Popen(command, cwd=arena.repo, stdout=subprocess.DEVNULL)
    until(lambda: "thinking" in arena.cheeseless("status").out)
    terminal.kill()
    terminal.wait()
    if reboot:
        for word in ("cheeseless _advance", "cheeseless turn"):
            for number in processes(arena, word):
                os.kill(number, signal.SIGKILL)
        until(lambda: not processes(arena, "cheeseless"))
    else:
        (arena.task.root / "home" / REFERENCE / "go").touch()

    said = go_on(arena)
    assert said.code == NEEDED and "approve" in said.out
    tries = [event["ok"] for event in arena.events("turn") if event["role"] == REFERENCE]
    assert tries == ([False, True] if reboot else [True])
    assert turns(arena).count(WRITER) == 1  # what was done is not done again
    arena.approve()
    assert go_on(arena).code == 0


def test_the_same_words_never_come_twice() -> None:
    """Two tasks have nothing in common that a search could confuse."""
    assert not set(Secrets.fresh().all) & set(Secrets.fresh().all)
    assert GOOD != IGNORES_SEP
