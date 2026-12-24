"""``/cheeseless/try-tests``: what the test writer sees when it tries its tests in its own box."""

from __future__ import annotations

import textwrap
from dataclasses import dataclass
from pathlib import Path

import pytest

import cheeseless
from cheeseless import suite
from cheeseless.config import SandboxConfig
from cheeseless.contract import parse
from cheeseless.sandbox import WORK, Box, Done, Mount, run

CRITERIA = """
task: greet
run: [python3, greet.py]
env: {WORD: hello}
criteria:
  - id: greets
    description: it greets
"""
GREETS = "import os, sys; print(os.environ['WORD'], *sys.argv[1:], sys.stdin.read())"
TESTS = """
import pytest
from helpers import WORD

@pytest.mark.criterion("greets", hint="a name")
def test_name(candidate):
    assert candidate.run(["you"], stdin="now").stdout == f"{WORD} you now\\n"

@pytest.mark.criterion("greets")
def test_mistake(candidate):
    assert candidate.run().stdout == "good morning\\n"
"""


@dataclass
class Desk:
    """The test writer's box: the project, its tests, and the command."""

    root: Path

    def write(self, name: str, text: str) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text))

    def shell(self, script: str, *more: Mount, path: tuple[str, ...] = ()) -> Done:
        tests = Mount(self.root / "acceptance", f"{WORK}/acceptance", "rw")
        command = suite.trial(self.root / "try-tests")
        mounts = (Mount(self.root / "work", WORK), tests, *command, *more)
        return run(Box(mounts, path=path), ["/bin/sh", "-c", script], timeout=60)

    def attempt(self, words: str = "") -> tuple[int, str]:
        done = self.shell(f"/cheeseless/try-tests {words}")
        return done.code, (done.out + done.err).decode()


@pytest.fixture
def desk(tmp_path: Path) -> Desk:
    made = Desk(tmp_path)
    (tmp_path / "work" / "acceptance").mkdir(parents=True)
    made.write("work/greet.py", GREETS)
    made.write("work/.git/HEAD", "ref: refs/heads/main")
    made.write("work/conftest.py", "raise SystemExit('this belongs to the project')")
    made.write("acceptance/contract/spec.md", "It greets.")
    made.write("acceptance/contract/criteria.yaml", CRITERIA)
    made.write("acceptance/hidden/helpers.py", "WORD = 'hello'")
    made.write("acceptance/hidden/test_greet.py", TESTS)
    return made


def test_the_tests_run_on_the_program_of_the_contract(desk: Desk) -> None:
    code, said = desk.attempt()
    first = said.splitlines()[0]
    assert "`python3 greet.py`" in first and "what counts is the host's run" in first.lower()
    assert code == 1 and "1 failed, 1 passed" in said
    assert "assert 'hello \\n' == 'good morning\\n'" in said
    assert "FAILED hidden/test_greet.py::test_mistake" in said
    assert not list(desk.root.rglob("__pycache__")) and not list(desk.root.rglob(".pytest_cache"))


def test_a_trial_and_the_real_run_agree(desk: Desk) -> None:
    desk.write(
        "acceptance/hidden/test_more.py",
        """
import pytest
@pytest.mark.parametrize("args", [["a b", ""], ["\\u017c"], [5]])
def test_args(candidate, args): assert candidate.run(args).stdout.startswith("hello ")
def test_error(candidate): assert candidate.run(stdin=b"\\xff").returncode == 0
def test_slow(candidate): candidate.run(timeout=0.001)
def test_misuse(candidate): candidate.run("--help")
""",
    )
    criteria, spec = (desk.root / f"acceptance/contract/{n}" for n in ("criteria.yaml", "spec.md"))
    report = suite.run_suite(
        parse(criteria.read_text(), spec.read_text()),
        desk.root / "acceptance",
        desk.root / "work",
        SandboxConfig(),
        timeout=60,
        call_timeout=20,
    )
    _code, said = desk.attempt("-v")
    assert len(report.tests) == 8 and 0 < len(report.failing()) < 8
    for test in report.tests:
        assert f"{test.id} {test.outcome.upper()}" in said


def test_any_other_program_and_arguments_for_pytest(desk: Desk) -> None:
    prototype = "printf 'import sys; print(\"good morning\")' > /tmp/mine.py; cd /tmp; "
    done = desk.shell(f"{prototype} /cheeseless/try-tests -q -k mistake -- python3 mine.py")
    assert done.code == 0 and b"`python3 /tmp/mine.py`" in done.out and b"1 passed" in done.out
    for place in ("acceptance/hidden/test_greet.py::test_name", "hidden/test_greet.py -k name"):
        code, said = desk.attempt(place)
        assert code == 0 and "1 passed" in said, said


def test_every_call_starts_afresh(desk: Desk) -> None:
    look = """
import os, pathlib
home = pathlib.Path.home()
print(sorted(os.listdir(".")), os.listdir(home), os.listdir(os.environ["TMPDIR"]))
for place in (".", home, os.environ["TMPDIR"]):
    pathlib.Path(place, "mark").write_text("x")
"""
    desk.write("work/greet.py", look)
    tests = """
def test_twice(candidate):
    first, second = candidate.run(), candidate.run()
    assert first.stdout == "['conftest.py', 'greet.py'] [] []\\n" and first == second
"""
    desk.write("acceptance/hidden/test_greet.py", tests)
    code, said = desk.attempt()
    assert code == 0, said


def test_the_build_comes_first(desk: Desk) -> None:
    built = CRITERIA.replace("[python3, greet.py]", "[./greet]") + (
        "build:\n  - [sh, -c, 'echo echo $WORD > greet']\n  - [chmod, +x, greet]\n"
    )
    desk.write("acceptance/contract/criteria.yaml", built)
    tests = "def test_built(candidate): assert candidate.run().stdout == 'hello\\n'"
    desk.write("acceptance/hidden/test_greet.py", tests)
    code, said = desk.attempt()
    assert code == 0 and "then `chmod +x greet`, then `./greet`" in said, said
    fails = built.replace("[chmod, +x, greet]", "[sh, -c, 'echo cannot download >&2; exit 3']")
    desk.write("acceptance/contract/criteria.yaml", fails)
    code, said = desk.attempt()
    assert code == 1 and "cannot download" in said and "test_built" not in said
    assert "failed here" in said and "/cheeseless/try-tests -- PROGRAM..." in said
    code, said = desk.attempt("-- echo hello")
    assert code == 0 and "cannot download" not in said


def test_a_program_that_does_not_end_or_does_not_exist(desk: Desk) -> None:
    desk.write("work/greet.py", "import time; time.sleep(60)")
    tests = "def test_slow(candidate): candidate.run(timeout=0.5)\ndef test_next(): pass"
    desk.write("acceptance/hidden/test_greet.py", tests)
    code, said = desk.attempt()
    assert code == 1 and "the program was still running after 0.5 s" in said
    assert "1 failed, 1 passed" in said
    tests = "def test_code(candidate): assert candidate.run().returncode == 127"
    desk.write("acceptance/hidden/test_greet.py", tests)
    assert desk.attempt("-- no-such-program")[0] == 0


def test_files_that_are_broken_say_so(desk: Desk) -> None:
    desk.write("acceptance/hidden/test_broken.py", "def test_x( pass")
    typo = "import pytest\n@pytest.mark.criterio('greets')\ndef test_x(): pass"
    desk.write("acceptance/hidden/test_typo.py", typo)
    code, said = desk.attempt()
    assert code == 2 and "SyntaxError" in said and "'criterio' not found in `markers`" in said
    desk.write("acceptance/contract/criteria.yaml", "task: greet\nrun: python3 greet.py\n")
    code, said = desk.attempt()
    assert code == 1 and "The contract cannot be used" in said and "run must be" in said
    (desk.root / "acceptance" / "contract" / "criteria.yaml").unlink()
    assert "criteria.yaml" in desk.attempt()[1]


def test_it_brings_its_own_python_and_nothing_that_is_not_needed(desk: Desk) -> None:
    desk.write("broken/python3", "#!/bin/sh\necho there is no Python here >&2; exit 1\n")
    (desk.root / "broken" / "python3").chmod(0o755)
    broken = Mount(desk.root / "broken", "/broken")
    script = "python3; /cheeseless/try-tests -q -- echo good morning; ls -R /cheeseless; "
    script += "find / -path /proc -prune -o -path '*/cheeseless/*' -name '*.py' -print 2>/dev/null"
    done = desk.shell(script, broken, path=("/broken",))
    assert done.err == b"there is no Python here\n" and b"1 failed, 1 passed" in done.out
    package = Path(cheeseless.__file__).parent  # the checkout may be called cheeseless as well
    paths = [Path(line) for line in done.out.decode().splitlines() if line.endswith(".py")]
    ours = {path.name for path in paths if path.is_relative_to(package)}
    assert ours == {"contract.py", "results.py", "tests.py", "trial.py"}


def test_what_the_host_would_send_back_is_said_right_away(desk: Desk) -> None:
    assert "send these tests back" not in desk.attempt()[1]
    one = TESTS.split("@pytest.mark.criterion")
    desk.write("acceptance/hidden/test_greet.py", "@pytest.mark.criterion".join(one[:2]))
    said = desk.attempt()[1]
    assert "send these tests back" in said and "greets has 1 hidden test(s), it needs 2" in said
