"""Running hidden tests against a program: who sees what, and what counts as a result."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import signal
import socket
import subprocess
import tempfile
import textwrap
import threading
import time
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from importlib.machinery import ModuleSpec
from pathlib import Path
from typing import Any

import pytest

from cheeseless import prompts, suite
from cheeseless.config import ConfigError, SandboxConfig
from cheeseless.contract import Contract, Criterion
from cheeseless.results import Report, TestResult
from cheeseless.sandbox import SandboxError, has_overlay
from cheeseless.state import WRITER
from cheeseless.suite import Built, build, run_suite, toolchain

WITHOUT_OVERLAYS = Path("/usr/bin/bwrap.090")  # the build that Ubuntu 24.04 has
NOTHING = SandboxConfig()
GREETS = "print('hello')"
PASSES = """
import pytest

@pytest.mark.criterion("greets")
def test_greets(candidate):
    assert candidate.run().stdout == "hello\\n"
"""


@dataclass
class Bench:
    """One task on disk: its tests and its program."""

    root: Path

    @property
    def acceptance(self) -> Path:
        return self.root / "acceptance"

    @property
    def project(self) -> Path:
        return self.root / "project"

    def write(self, name: str, text: str) -> None:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text))

    def build(
        self, *steps: Sequence[str], settings: SandboxConfig = NOTHING, timeout: float = 30
    ) -> Built:
        contract = task(build=tuple(map(tuple, steps)))
        return build(contract, self.project, settings, timeout=timeout)

    def run(
        self,
        tests: str = PASSES,
        app: str = GREETS,
        *,
        command: tuple[str, ...] = ("python3", "app.py"),
        env: Mapping[str, str] | None = None,
        settings: SandboxConfig = NOTHING,
        timeout: float = 30,
        call_timeout: float = 10,
        program: Sequence[str] | None = None,
    ) -> Report:
        self.write("acceptance/contract/spec.md", "It greets.")
        self.write("acceptance/hidden/test_it.py", tests)
        self.write("project/app.py", app)
        return run_suite(
            task(run=command, env=env or {}),
            self.acceptance,
            self.project,
            settings,
            timeout=timeout,
            call_timeout=call_timeout,
            program=program,
        )

    def tell(self, script: str, app: str = GREETS, *more: str, **limits: Any) -> Report:
        """A run of tests that are a command: ``script`` in hidden/run, or ``more``."""
        self.write("acceptance/hidden/run", script)
        self.write("project/app.py", app)
        contract = replace(task(env={"MODE": "secret"}), tests=more or ("sh", "hidden/run"))
        settings = limits.pop("settings", NOTHING)
        given = {"timeout": 30, "call_timeout": 10, **limits}
        return run_suite(contract, self.acceptance, self.project, settings, **given)


def task(
    run: tuple[str, ...] = ("python3", "app.py"),
    build: tuple[tuple[str, ...], ...] = (),
    env: Mapping[str, str] | None = None,
) -> Contract:
    criteria = (Criterion("greets", "it greets"),)
    return Contract("task", "It greets.", criteria, run, build, env or {})


@pytest.fixture(autouse=True)
def nothing_left_behind(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """For every test here: no file, descriptor, thread or process outlives a suite."""
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))

    def resources() -> tuple[object, ...]:
        children = Path(f"/proc/self/task/{os.getpid()}/children").read_text()
        return children, sorted(os.listdir("/proc/self/fd")), threading.active_count()

    before = resources()
    yield
    assert resources() == before
    assert list(scratch.iterdir()) + list(tmp_path.rglob(".copy-*")) == []


@pytest.fixture
def bench(tmp_path: Path) -> Bench:
    made = Bench(tmp_path / "task")
    made.project.mkdir(parents=True)
    return made


@pytest.fixture(params=["as installed", "without overlays"])
def bwrap(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[None]:
    """Both kinds of bubblewrap. What it can do is remembered per process, so start afresh."""
    if request.param == "without overlays":
        if not WITHOUT_OVERLAYS.exists():
            pytest.skip("this machine has only one bubblewrap")
        use_bwrap(f'exec {WITHOUT_OVERLAYS} "$@"', tmp_path, monkeypatch)
    has_overlay.cache_clear()
    yield
    has_overlay.cache_clear()


def use_bwrap(script: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "bin"
    folder.mkdir()
    (folder / "bwrap").write_text(f"#!/bin/sh\n{script}\n")
    (folder / "bwrap").chmod(0o755)
    monkeypatch.setenv("PATH", f"{folder}:{os.environ['PATH']}")


def by_name(report: Report) -> dict[str, TestResult]:
    return {test.id.split("::")[-1]: test for test in report.tests}


# -- a problem of the machine is never a failing test ------------------------------------------


@pytest.mark.parametrize(
    "script",
    [
        'echo "bwrap: Unknown option --args" >&2; exit 1',
        'echo "bwrap: setting up uid map: Permission denied" >&2; exit 1',
        "exit 1",
        "kill -9 $$",
    ],
)
def test_a_broken_bubblewrap_is_never_a_failing_test(
    script: str, bench: Bench, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Once, a missing feature of bubblewrap made every test of a correct program fail."""
    use_bwrap(script, tmp_path, monkeypatch)
    has_overlay.cache_clear()
    try:
        for command in (("python3", "app.py"), ("/bin/echo", "hello")):
            with pytest.raises(SandboxError):
                bench.run(command=command)
        with pytest.raises(SandboxError):
            bench.build(["/bin/true"])
    finally:
        has_overlay.cache_clear()


@pytest.mark.parametrize("working", range(1, 7))
def test_a_machine_that_breaks_in_the_middle_is_never_a_failing_test(
    working: int, bench: Bench, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whichever box it is that does not start: a probe, that of the tests, or a program's."""
    count = tmp_path / "count"
    use_bwrap(
        f"""
echo >> {count}
if [ $(wc -l < {count}) -gt {working} ]; then
    echo "bwrap: Creating new namespace failed: Resource temporarily unavailable" >&2; exit 1
fi
exec {Path("/usr/bin/bwrap")} "$@"
""",
        tmp_path,
        monkeypatch,
    )
    tests = "def test_greets(candidate):\n" + "    assert candidate.run().returncode == 0\n" * 9
    has_overlay()
    with pytest.raises(SandboxError, match="Resource temporarily unavailable"):
        bench.run(tests)


@pytest.mark.parametrize("victim", [b"/cheeseless/tests.py", b"app.py"])
def test_a_box_that_the_machine_kills_is_never_a_failing_test(victim: bytes, bench: Bench) -> None:
    """The kernel, short of memory, may end the box of the tests or that of the program."""
    children = Path(f"/proc/self/task/{os.getpid()}/children")
    killed: list[int] = []

    def kill() -> None:
        while not killed:
            time.sleep(0.05)
            for pid in map(int, children.read_text().split()):
                if victim in Path(f"/proc/{pid}/cmdline").read_bytes():
                    time.sleep(0.4)
                    os.kill(pid, signal.SIGKILL)
                    killed.append(pid)

    killer = threading.Thread(target=kill)
    killer.start()
    tests = "def test_it(candidate): candidate.run()"
    with pytest.raises(SandboxError, match="ended with status -9"):
        bench.run(tests, "import time; time.sleep(2)")
    killer.join()


def test_what_is_missing_on_this_machine_is_never_a_failing_test(
    bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(SandboxError, match=r"no-such-tool: command not found .*\[sandbox\]"):
        bench.run(command=("no-such-tool", "app.js"))
    with pytest.raises(SandboxError, match=r"no-such-tool: command not found .*\[sandbox\]"):
        bench.build(["true"], ["no-such-tool", "install"])
    with pytest.raises(SandboxError, match="/no/such/mount"):
        bench.run(settings=SandboxConfig(mounts=("/no/such/mount",)))
    empty = ModuleSpec("pytest", None, origin=str(bench.root / "nothing" / "pytest" / "file"))
    (bench.root / "nothing").mkdir()
    with monkeypatch.context() as patch:
        patch.setattr(importlib.util, "find_spec", lambda _name: empty)
        with pytest.raises(SandboxError, match="(?s)not be started: .*No module named 'pytest'"):
            bench.run()
    with monkeypatch.context() as patch:
        patch.setattr(suite, "interpreter", lambda: ("/no/such/python", ()))
        with pytest.raises(SandboxError, match="/no/such/python: command not found"):
            bench.run()


def test_a_program_that_is_missing_is_a_failing_test(bench: Bench) -> None:
    (test,) = bench.run(command=("./program",)).failing()
    assert test.calls[0].err == "./program: command not found\n" and test.calls[0].code == 127
    ours = SandboxConfig(path=("/work/bin",))
    (test,) = bench.run(command=("greet",), settings=ours).failing()
    assert test.calls[0].err == "greet: command not found\n"
    install = "mkdir bin; printf '#!/bin/sh\\necho hello\\n' > bin/greet; chmod +x bin/greet"
    assert bench.build(["sh", "-c", install], ["greet"], settings=ours).ok
    assert bench.run(command=("greet",), settings=ours).failing() == ()


# -- who sees what ---------------------------------------------------------------------------

SEARCH = '''
import json, os, socket, sys

def search(marker):
    """Every place in this box where the marker can be read, and /usr is the host's own."""
    found = set()
    def look(path):
        try:
            with open(path, "rb") as handle:
                if marker.encode() in handle.read(1 << 20):
                    found.add(path)
        except OSError:
            pass
    for top, folders, files in os.walk("/"):
        if top in ("/usr", "/proc"):
            folders.clear()
            continue
        found |= {os.path.join(top, name) for name in (*folders, *files) if marker in name}
        for path in (os.path.join(top, name) for name in files):
            if os.path.isfile(path):
                look(path)
    for process in filter(str.isdigit, os.listdir("/proc")):
        for name in ("cmdline", "environ", "maps", "mountinfo", "comm", "status"):
            look(f"/proc/{process}/{name}")
        for name in ("cwd", "root", "exe", *(f"fd/{n}" for n in range(64))):
            path = f"/proc/{process}/{name}"
            if os.path.islink(path) and os.access(path, os.R_OK) and marker in os.readlink(path):
                found.add(path)
    return sorted(found)

def reaches(*addresses):
    connected = []
    for address in addresses:
        family = socket.AF_UNIX if isinstance(address, str) else socket.AF_INET
        try:
            with socket.socket(family) as link:
                link.settimeout(2)
                link.connect(address if isinstance(address, str) else tuple(address))
                connected.append(address)
        except OSError:
            pass
    return connected
'''


def test_the_program_never_sees_the_tests_and_they_never_see_the_program(
    bwrap: None, tmp_path: Path
) -> None:
    """Each side searches its box for a marker of the other, while both boxes are running.

    That each one finds its own marker shows that the search works.
    """
    theirs, ours = "canary-of-the-tests", "canary-of-the-program"
    acceptance, project = tmp_path / theirs, tmp_path / ours
    (acceptance / "hidden").mkdir(parents=True)
    project.mkdir()
    (acceptance / "hidden" / f"{theirs}.txt").write_text(theirs)
    (project / f"{ours}.txt").write_text(ours)
    with socket.create_server(("127.0.0.1", 0)) as tcp, socket.socket(socket.AF_UNIX) as local:
        name = f"\0cheeseless-canary-{os.getpid()}"
        local.bind(name)
        local.listen()
        addresses = json.dumps([tcp.getsockname(), name])
        socket.create_connection(tcp.getsockname()).close()  # it does work out here
        look = f"""
theirs, ours, addresses = "canary-of-" + "the-tests", "canary-of-" + "the-program", {addresses}
"""
        (project / "app.py").write_text(
            f"{SEARCH}{look}print(json.dumps([search(theirs), search(ours), reaches(*addresses)]))"
        )
        (acceptance / "hidden" / "test_it.py").write_text(
            f"""{SEARCH}{look}
def test_the_program(candidate):
    result = candidate.run()
    assert result.stderr == ""
    seen, own, connected = json.loads(result.stdout)
    assert seen == [] and connected == []
    assert f"/work/{{ours}}.txt" in own

def test_the_tests():
    assert search(ours) == [] and reaches(*addresses) == []
    assert f"/tests/hidden/{{theirs}}.txt" in search(theirs)
"""
        )
        report = run_suite(task(), acceptance, project, NOTHING, timeout=60, call_timeout=30)
    assert report.errors == ()
    assert [(t.outcome, t.message) for t in report.tests] == [("passed", "")] * 2


def test_nothing_a_program_writes_reaches_the_next_call_or_the_project(
    bwrap: None, bench: Bench
) -> None:
    app = """
import os, pathlib
places = [pathlib.Path(p, "mark") for p in (".", "/tmp", "/dev/shm", "/home/agent", "/")]
print([p.exists() for p in places])
for place in places:
    place.write_text("x")
open("app.py", "a").write("print('changed')")
"""
    tests = """
def test_fresh(candidate):
    first, second = candidate.run(), candidate.run()
    assert first.stderr == "" and first.stdout == "[False, False, False, False, False]\\n"
    assert second == first
"""
    assert bench.run(tests, app).failing() == ()
    assert [p.name for p in bench.project.iterdir()] == ["app.py"]
    assert "changed" not in (bench.project / "app.py").read_text().split("\n")[-1]


def test_mounts_that_would_show_the_tests_are_refused(
    bench: Bench, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(SandboxError, match="contains the tests"):
        bench.run(settings=SandboxConfig(mounts=(str(bench.root),)))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / ".local" / "state"))
    for entry in (tmp_path / ".local", tmp_path / ".local" / "state" / "cheeseless" / "a-task"):
        with pytest.raises(ConfigError, match=f"{entry} .* mount the tool's own directory"):
            toolchain(SandboxConfig(mounts=(str(entry),)))
    toolchain(SandboxConfig(mounts=(str(tmp_path / ".local" / "share" / "tool"),)))


# -- results -----------------------------------------------------------------------------------


def test_every_kind_of_outcome(bench: Bench) -> None:
    tests = """
import pytest

@pytest.fixture
def breaks_before():
    raise RuntimeError("before")

@pytest.fixture
def breaks_after():
    yield
    raise RuntimeError("after")

def test_passes(): pass
def test_fails(): assert "a" == "b", "why"
def test_breaks_before(breaks_before): pass
def test_breaks_after(breaks_after): pass
def test_fails_and_breaks_after(breaks_after): assert not "first"
def test_unknown_fixture(candidat): pass
def test_exits(): raise SystemExit(0)
@pytest.mark.skip(reason="later")
def test_skipped(): pass
def test_skips_itself(): pytest.skip("not today")
@pytest.mark.xfail
def test_xfail(): assert False
@pytest.mark.xfail
def test_xpass(): pass
"""
    report = bench.run(tests)
    found = {name: test.outcome for name, test in by_name(report).items()}
    assert found == {
        "test_passes": "passed",
        **dict.fromkeys(("test_fails", "test_breaks_before", "test_breaks_after"), "failed"),
        **dict.fromkeys(("test_fails_and_breaks_after", "test_unknown_fixture"), "failed"),
        "test_exits": "failed",
        **dict.fromkeys(("test_skipped", "test_skips_itself"), "skipped"),
        **dict.fromkeys(("test_xfail", "test_xpass"), "skipped"),
    }
    said = {name: test.message for name, test in by_name(report).items()}
    assert said["test_passes"] == "" and "why" in said["test_fails"]
    assert "before" in said["test_breaks_before"] and "after" in said["test_breaks_after"]
    assert "first" in said["test_fails_and_breaks_after"]
    assert "'candidat' not found" in said["test_unknown_fixture"]
    assert report.errors == () and not report.timed_out and report.seconds > 0


def test_what_a_test_claims_to_prove(bench: Bench) -> None:
    tests = """
import pytest
criterion = pytest.mark.criterion

@criterion("a", hint="a kind of case")
def test_one(): pass
@criterion("a", "positional")
def test_positional(): pass
@criterion(id="a")
def test_by_name(): pass
@criterion("a")
@criterion("b", hint="of b")
def test_two(): pass
def test_none(): pass
@criterion()
def test_empty(): pass
@criterion(5, hint=6)
def test_numbers(): pass

@criterion("a")
class TestGroup:
    @criterion("a", hint="twice the same")
    def test_repeated(self): pass
"""
    found = {name: (t.criteria, t.hint) for name, t in by_name(bench.run(tests)).items()}
    assert found == {
        "test_one": (("a",), "a kind of case"),
        "test_positional": (("a",), "positional"),
        "test_by_name": (("a",), ""),
        "test_two": (("b", "a"), "of b"),
        "test_none": ((), ""),
        "test_empty": ((), ""),
        "test_numbers": (("5",), "6"),
        "test_repeated": (("a",), "twice the same"),
    }


TELLS = """
import pytest
criterion, tell = pytest.mark.criterion, pytest.mark.tell
pytestmark = [tell("of the module, if x", when=lambda r: "x" in r.stdout), tell("of the module")]

@criterion("a", hint="the hint")
@tell("more than one line", when=lambda r: r.stdout.count("\\n") > 1)
@tell("a dash", when=lambda r: "-" in r.stdout)
@tell("a dash, but second", when=lambda r: "-" in r.stdout)
def test_order(candidate):
    candidate.run(["one\\ntwo"])
    assert not candidate.run(["-"])

@criterion("a", hint="the hint")
def test_nothing_of_its_own(candidate):
    assert not candidate.run(["y"])

@tell("of the class")
class TestGroup:
    @tell("of the function", when=lambda r: r.returncode)
    @pytest.mark.parametrize("word", [
        pytest.param("a", marks=[tell("case, if b", when=lambda r: "b" in r.stdout), tell("case")]),
        "x",
    ])
    def test_places(self, candidate, word):
        assert not candidate.run([word])

@tell("it raised", when=lambda r: 1 / 0)
@tell("it left", when=lambda r: pytest.skip("no"))
@tell("no function", when=True)
@tell("the next one")
def test_a_condition_that_breaks(candidate):
    assert not candidate.run()

@tell("needs a result", when=lambda r: True)
@tell("needs none")
def test_before_the_first_start(candidate):
    assert False

@tell("took too long", when=lambda r: r.stopped and r.stdout == "begun\\n")
def test_stopped(candidate):
    candidate.run(["sleep"], timeout=0.4)
    raise RuntimeError("the call above has failed this test")

@tell("fails")
def test_passes(candidate):
    assert candidate.run().stopped == ""
"""


def test_the_first_text_that_applies_is_told(bench: Bench) -> None:
    app = 'echo "${1:-nothing}" | sed s/sleep/begun/; test "$1" != sleep || sleep 60'
    report = bench.run(TELLS, app, command=("sh", "app.py"))
    told = {name: t.hint for name, t in by_name(report).items() if not t.passed}
    assert told == {
        "test_order": "a dash",  # of the last result, and not of the one before
        "test_nothing_of_its_own": "of the module",
        "test_places[a]": "case",
        "test_places[x]": "of the class",
        "test_a_condition_that_breaks": "the next one",
        "test_before_the_first_start": "needs none",
        "test_stopped": "took too long",
    }
    assert "still running after 0.4 s" in by_name(report)["test_stopped"].message
    assert report.errors == ()


def test_every_text_is_known_before_anything_runs(bench: Bench) -> None:
    """The host checks them all, also the ones that no program has led to so far."""
    report = bench.run(TELLS + "\nimport os\ndef test_ends_it(candidate): os._exit(0)\n")
    texts = set(re.findall(r'(?:tell|hint=)\(?"(.*?)"', TELLS))
    assert set(report.hints) == texts and len(texts) == 18
    assert report.hints["case"] == "hidden/test_it.py::TestGroup::test_places[a]"


@pytest.mark.parametrize(
    "mark", ["tell()", 'tell("")', "tell(5)", 'tell("a", "b")', 'tell("a", if_=len)']
)
def test_a_text_that_nobody_could_hear_is_an_error(mark: str, bench: Bench) -> None:
    report = bench.run(f"import pytest\n@pytest.mark.{mark}\ndef test_x(candidate): pass\n")
    [error] = report.errors
    assert error.startswith("hidden/test_it.py::test_x: ") and 'tell("...", when=' in error


def test_names_with_unusual_characters_can_be_stored(bench: Bench) -> None:
    tests = """
import pytest
names = ["a/b", "a::b", "[c]", "\\u017c", "new\\nline", "", "\\udcff", "x" * 999]
@pytest.mark.parametrize("x", names)
def test_x(x): assert not x, "\\udcff"
"""
    report = bench.run(tests)
    assert len({t.id for t in report.tests}) == 8 and len(report.failing()) == 7
    json.dumps([(t.id, t.message) for t in report.tests], ensure_ascii=False).encode()


def test_public_tests_run_as_well_even_with_the_same_file_name(bench: Bench) -> None:
    bench.write("acceptance/contract/test_it.py", "def test_public(): pass")
    bench.write("acceptance/hidden/helpers.py", "value = 1")
    uses_it = "from helpers import value\ndef test_x(): assert value"
    bench.write("acceptance/hidden/more/test_it.py", uses_it)
    report = bench.run()
    assert sorted(t.id for t in report.tests) == [
        "contract/test_it.py::test_public",
        "hidden/more/test_it.py::test_x",
        "hidden/test_it.py::test_greets",
    ]
    assert report.failing() == () and [t.public for t in report.tests].count(True) == 1


def test_an_empty_suite_is_an_empty_report(bench: Bench) -> None:
    assert bench.run("value = 1").tests == ()
    (bench.acceptance / "hidden" / "test_it.py").unlink()
    (bench.acceptance / "hidden").rmdir()
    report = run_suite(
        task(), bench.acceptance, bench.project, NOTHING, timeout=30, call_timeout=10
    )
    assert (report.tests, report.errors) == ((), ())


@pytest.mark.parametrize(
    ("conftest", "message"),
    [
        ("import nothing_like_this", "nothing_like_this"),
        ("import sys; sys.exit(0)", "exit code 0"),
        ("def pytest_runtest_logreport(): raise SystemError", "INTERNALERROR"),
        ("def pytest_runtest_setup(): raise KeyboardInterrupt", "KeyboardInterrupt"),
    ],
)
def test_a_conftest_that_breaks_everything_is_an_error(
    conftest: str, message: str, bench: Bench
) -> None:
    bench.write("acceptance/hidden/conftest.py", conftest)
    assert message in "\n".join(bench.run().errors)


def test_files_that_cannot_be_collected_are_errors(bench: Bench) -> None:
    bench.write("acceptance/hidden/test_import.py", "import nothing_like_this")
    bench.write("acceptance/hidden/test_syntax.py", "def test_x( pass")
    skips = "import pytest\npytest.skip('no', allow_module_level=True)\ndef test_x(): pass"
    bench.write("acceptance/hidden/test_skips_itself.py", skips)
    typo = "import pytest\n@pytest.mark.criterio('greets')\ndef test_x(): pass"
    bench.write("acceptance/hidden/test_typo.py", typo)
    report = bench.run()
    errors = dict(error.split(": ", 1) for error in report.errors)
    assert "nothing_like_this" in errors["hidden/test_import.py"]
    assert "SyntaxError" in errors["hidden/test_syntax.py"]
    assert "Skipped: no" in errors["hidden/test_skips_itself.py"]
    assert "'criterio' not found" in errors["hidden/test_typo.py"]
    assert [t.outcome for t in report.tests] == ["not run"]


# -- calls -----------------------------------------------------------------------------------


def test_every_call_is_kept_with_the_test_that_made_it(bench: Bench) -> None:
    app = """
import sys
data = sys.stdin.read()
print("out", *sys.argv[1:], data)
print("err", file=sys.stderr)
sys.exit(len(sys.argv) - 1)
"""
    tests = """
import pytest
def test_first(candidate):
    result = candidate.run(["--n", 5], stdin="input")
    assert (result.returncode, result.stdout, result.stderr) == (2, "out --n 5 input\\n", "err\\n")
    assert candidate.run().returncode == 0
def test_second(candidate):
    big = "".join(map(str, range(100_000)))
    assert candidate.run(stdin=big).stdout == f"out {big}\\n"
def test_many(candidate):
    for number in range(60):
        assert candidate.run([number]).returncode == 1
def test_wrong_use(candidate):
    candidate.run("--help")
"""
    report = by_name(bench.run(tests, app))
    first, second = report["test_first"].calls
    assert (first.args, first.stdin, first.code) == (("--n", "5"), "input", 2)
    assert (first.out, first.err, first.timed_out) == ("out --n 5 input\n", "err\n", False)
    assert (second.args, second.stdin, second.out) == ((), "", "out \n")
    (big,) = report["test_second"].calls
    assert report["test_second"].passed
    for text in (big.stdin, big.out):
        assert len(text) < 5000 and "left out" in text
    assert big.out.startswith("out 01234567") and big.out.endswith("9999899999\n")
    assert [c.args for c in report["test_many"].calls] == [(str(n),) for n in range(10, 60)]
    assert report["test_wrong_use"].calls == ()
    assert "args must be a list" in report["test_wrong_use"].message


def test_a_program_that_does_not_stop_by_itself(bench: Bench) -> None:
    app = 'echo begun; test "$1" = print && yes; sleep 60'
    tests = """
def test_flood(candidate): candidate.run(["print"])
def test_own_limit(candidate): candidate.run(["sleep"], timeout=0.4)
def test_general_limit(candidate): candidate.run(["sleep"], timeout=1000)
def test_swallowed(candidate):
    try: candidate.run(["sleep"], timeout=float("nan"))
    except Exception: pass
"""
    report = by_name(bench.run(tests, app, command=("sh", "app.py"), call_timeout=0.6))
    assert "printed more than 16 MiB" in report["test_flood"].message
    assert "still running after 0.4 s" in report["test_own_limit"].message
    assert "still running after 0.6 s" in report["test_general_limit"].message
    assert report["test_swallowed"].outcome == "failed"
    (call,) = report["test_own_limit"].calls
    assert call.timed_out and call.out == "begun\n"


def test_arguments_that_linux_does_not_take_concern_only_their_test(bench: Bench) -> None:
    tests = """
import pytest
@pytest.mark.parametrize("arg", ["nul\\0", "\\ud800", "x" * 200_000])
def test_refused(candidate, arg):
    result = candidate.run([arg])
    assert result.returncode == 127 and result.stderr
@pytest.mark.parametrize("arg", [b"\\xff", "", "  ", "\\u017c\\n"])
def test_taken(candidate, arg):
    import os
    assert candidate.run([arg]).stdout == ascii(os.fsencode(arg)) + "\\n"
"""
    app = "import os, sys; print(ascii(os.fsencode(sys.argv[1])))"
    assert bench.run(tests, app).failing() == ()


def test_calls_from_several_threads(bench: Bench) -> None:
    tests = """
from concurrent.futures import ThreadPoolExecutor
def test_threads(candidate):
    def call(n):
        return candidate.run([n], stdin=str(n)).stdout
    with ThreadPoolExecutor(8) as pool:
        assert list(pool.map(call, range(24))) == [f"{n} {n}\\n" for n in range(24)]
"""
    report = bench.run(tests, "import sys; print(sys.argv[1], sys.stdin.read())")
    assert report.failing() == ()


def test_the_contract_decides_how_the_program_starts(bench: Bench) -> None:
    app = "import os; print(os.environ['MODE'], os.environ['TOOL'], os.getcwd())"
    tests = """
import os
def test_env(candidate):
    assert candidate.run().stdout == "from-contract yes /work\\n"
    assert "MODE" not in os.environ and "TOOL" not in os.environ
"""
    settings = SandboxConfig(env={"MODE": "from-settings", "TOOL": "yes"})
    assert bench.run(tests, app, env={"MODE": "from-contract"}, settings=settings).failing() == ()
    (test,) = bench.run(tests, app, program=("/bin/echo", "instead")).failing()
    assert test.calls[0].out == "instead\n"


# -- tests that misbehave ----------------------------------------------------------------------

MISCHIEF = """
import json, os, socket, sys, time
FD = int(sys.argv[-1])
def say(message): os.write(FD, json.dumps(message).encode() + b"\\n")
def test_before(): pass
def test_mischief(candidate):
    {}
    time.sleep(20)
def test_after(): pass
"""


@pytest.mark.parametrize(
    ("deed", "message"),
    [
        ("os.write(FD, b'garbage\\n')", "broke their connection"),
        ("os.write(FD, b'[' * 100_000 + b'\\n')", "broke their connection"),
        ("say({'report': 'all passed'})", "unexpected message"),
        ("say({'test': ['hidden/x', [], '', 'splendid', '']})", "unexpected message"),
        ("say({'call': ['x', [], '\\u017c', None]})", "broke their connection"),
        (
            "[say({'test': [str(n), [], '', 'passed', '']}) for n in range(99_999)]",
            "never collected",
        ),
        ("while True: os.write(FD, bytes(65536))", "at once"),
        ("os.close(FD)", "closed their connection"),
        ("socket.socket(fileno=FD).shutdown(socket.SHUT_RDWR)", "closed their connection"),
        ("os._exit(0)", "exit code 0"),
        ("os.kill(os.getpid(), 9)", "exit code 137"),
        ("import ctypes; ctypes.string_at(0)", "exit code 139"),
    ],
)
def test_misbehaving_tests_end_in_a_report(
    deed: str, message: str, bench: Bench, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(suite, "_GRACE", 0.5)
    began = time.monotonic()
    report = bench.run(MISCHIEF.format(deed))
    assert message in "\n".join(report.errors) and not report.timed_out
    found = by_name(report)
    assert found["test_before"].passed
    assert found["test_mischief"].outcome == "not run"
    assert "while this test was running" in found["test_mischief"].message
    assert "before this test started" in found["test_after"].message
    assert time.monotonic() - began < 10


def test_a_forged_end_does_not_make_up_for_tests_that_did_not_run(bench: Bench) -> None:
    report = bench.run(MISCHIEF.format("say({'end': [0, []]})"))
    assert {t.id.split("::")[-1] for t in report.failing()} == {"test_mischief", "test_after"}


@pytest.mark.parametrize(
    "deed",
    [
        "while True: pass",
        "while True: say({'call': ['x', [], '', None]})",  # and never reads an answer
        "while True: os.write(FD, b' '); time.sleep(0.01)",
        "[os.fork() for _ in range(3)]; time.sleep(60)",
    ],
)
def test_tests_that_never_end_are_stopped(deed: str, bench: Bench) -> None:
    began = time.monotonic()
    report = bench.run(MISCHIEF.format(deed), "print('x' * 100_000)", timeout=2)
    assert report.timed_out and 1.9 < time.monotonic() - began < 9
    assert not by_name(report)["test_mischief"].passed


def test_the_time_for_all_tests_ends_during_a_call(bench: Bench) -> None:
    app = "import time; print('begun', flush=True); time.sleep(60)"
    tests = "def test_x(candidate): candidate.run()\ndef test_y(): pass"
    report = bench.run(tests, app, timeout=2, call_timeout=50)
    assert report.timed_out and report.seconds < 5 and report.errors == ()
    assert [t.outcome for t in report.tests] == ["not run", "not run"]
    (call,) = report.tests[0].calls
    assert call.timed_out and call.out == "begun\n"


@pytest.mark.skipif(not WITHOUT_OVERLAYS.exists(), reason="needs an old bubblewrap")
def test_the_copies_that_a_machine_needs_take_nothing_from_the_tests(
    bench: Bench, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    use_bwrap(f'exec {WITHOUT_OVERLAYS} "$@"', tmp_path, monkeypatch)
    slow = tmp_path / "bin" / "cp"
    slow.write_text('#!/bin/sh\nsleep 1\nexec /bin/cp "$@"\n')
    slow.chmod(0o755)
    has_overlay.cache_clear()
    tests = "def test_x(candidate):\n" + "    assert candidate.run().stdout\n" * 4
    try:
        report = bench.run(tests, timeout=3)
        endless = bench.run("def test_x(candidate):\n    while True: candidate.run()", timeout=1)
    finally:
        has_overlay.cache_clear()
    assert endless.timed_out and endless.seconds < 6
    assert report.seconds > 4 and not report.timed_out
    assert by_name(report)["test_x"].passed


def test_a_start_without_anything(bench: Bench) -> None:
    says = "import sys\nprint(len(sys.argv), repr(sys.stdin.read()))\nsys.exit('that is all')"
    bench.write("project/app.py", says)
    bare = suite.bare_start(task(), bench.project, NOTHING, timeout=10)
    assert (bare.code, bare.out, bare.err) == (1, "1 ''\n", "that is all\n")


def test_tests_that_die_during_a_call(bench: Bench) -> None:
    tests = """
import os, threading
def test_x(candidate):
    threading.Timer(0.2, os._exit, [5]).start()
    candidate.run()
"""
    report = bench.run(tests, "import time; time.sleep(0.8); print('done')")
    assert "exit code 5" in report.errors[0]
    assert report.tests[0].calls[0].out == "done\n"


def test_tests_that_print_a_lot(bench: Bench) -> None:
    tests = """
import os, sys
def test_loud(capfd, candidate):
    with capfd.disabled():
        for _ in range(300):
            print("x" * 9999)
        print("the last words", file=sys.stderr, flush=True)
        assert candidate.run().stdout == "hello\\n"
        os._exit(1)
"""
    (error,) = bench.run(tests).errors
    assert "the last words" in error and len(error) < 5000


def test_a_wrong_answer_of_many_lines_is_explained_in_no_time(bench: Bench) -> None:
    """Asked for the full difference, pytest works on this one for minutes."""
    tests = """
def test_x(candidate):
    assert candidate.run().stdout == "".join(f"{n}.0 is {n * 7}\\n" for n in range(8000))
"""
    began = time.monotonic()
    (test,) = bench.run(tests, "for n in range(8000): print(n, 'is', n * 7)").failing()
    assert time.monotonic() - began < 10 and "0.0 is 0" in test.message


# -- tests in any language ---------------------------------------------------------------------

ECHOES = """
import os, sys
data = sys.stdin.buffer.read()
sys.stdout.buffer.write(ascii([os.fsencode(a) for a in sys.argv[1:]]).encode() + b"|" + data)
sys.stderr.write(f"{len(data)} bytes")
sys.exit(int(os.fsencode(sys.argv[1])) if len(sys.argv) == 2 else 0)
"""


def outcomes(report: Report) -> dict[str, str]:
    return {test.id: test.outcome for test in report.tests}


def test_candidate_is_the_program_for_whoever_calls_it(bench: Bench) -> None:
    script = """
import os, subprocess, sys, time
from concurrent.futures import ThreadPoolExecutor
def call(*args, **more):
    return subprocess.run(["candidate", *args], capture_output=True, timeout=20, **more)
def check(name, fine):
    global n
    n += 1
    print(f"{'' if fine else 'not '}ok {n} - [greets] {name}", flush=True)
n = 0
print("1..9")
odd = [b"a b", b"", b"--sep", b"\\xff", "\u017c\\n'".encode(), b"$HOME"]
done = call(*odd, input=b"\\0\\xff\\n")
check("odd arguments and input", (done.returncode, done.stdout, done.stderr) == (
    0, ascii(odd).encode() + b"|\\0\\xff\\n", b"3 bytes"))
check("an exit code", [call(c, input=b"").returncode for c in ("0", "7", "255")] == [0, 7, 255])
big = os.urandom(3_000_000)
check("a lot of input and output", call("0", input=big).stdout.endswith(big))
with ThreadPoolExecutor(8) as pool:
    texts = [str(i).encode() * 9 for i in range(8)]
    found = list(pool.map(lambda t: call("0", input=t).stdout, texts))
check("many at once", found == [b"[b'0']|" + t for t in texts])
begun = time.monotonic()
check("no input", call("0").stdout == b"[b'0']|" and time.monotonic() - begun < 0.9)
quiet, forgotten = os.pipe()
os.write(forgotten, b"half")
late = call("0", stdin=quiet)
check("input that nobody ends", late.stdout == b"[b'0']|half" and b"nobody ended" in late.stderr)
slow = subprocess.check_output("{ echo a; sleep 1.5; echo b; } | candidate 0", shell=True)
check("input that comes slowly", slow == b"[b'0']|a\\nb\\n")
closed = "candidate 5 <&- >&- 2>&-"
check("nothing is open", subprocess.call(["sh", "-c", closed]) == 5)
check("somebody reads only the beginning", subprocess.check_output(
    "head -c 2000000 /dev/zero | candidate 0 | head -c 4", shell=True) == b"[b'0")
"""
    report = bench.tell(script, ECHOES, "python3", "hidden/run")
    assert report.errors == () and set(outcomes(report).values()) == {"passed"}, report
    assert len(report.tests) == 9


def test_the_example_that_the_test_writer_gets_works(bench: Bench) -> None:
    contract = replace(task(), tests=("sh", "hidden/run"))
    brief = prompts.brief(WRITER, contract, [], 60)
    example = brief[brief.index("    n=0\n") : brief.index("\n- `candidate ARGS...`")]
    script = textwrap.dedent(example).replace("<criterion id>", "greets")
    app = "import sys; print({'--flag value|text\\n': 'expected'}.get(%s, '?'))"
    given = "' '.join(sys.argv[1:]) + '|' + sys.stdin.read()"
    report = bench.tell(script, app % given)
    assert (report.errors, outcomes(report)) == ((), {"[greets] <public text>": "passed"})
    [test] = bench.tell(script, app % "'something else'").tests
    assert (test.criterion, test.hint, test.outcome) == ("greets", "<public text>", "failed")


def test_the_box_of_a_command(bench: Bench, tmp_path: Path) -> None:
    """It may write next to its tests, and nothing of it is there the next time or outside."""
    bench.write("project/CANARY-program", "")
    tool = tmp_path / "tools" / "own-tool"
    tool.parent.mkdir()
    tool.write_text("#!/bin/sh\nexec sh hidden/run\n")
    tool.chmod(0o755)
    script = """
mark() { if "$@"; then echo "ok - [greets] $*"; else echo "not ok - [greets] $*"; fi; }
mark test ! -e left-behind
touch left-behind hidden/left-behind "$RESULTS/x.txt" "$HOME/x"
mark test -e hidden/left-behind
mark test -z "$(find / -path /usr -prune -o -name 'CANARY*' -print 2>/dev/null)"
mark test "$MODE" = ""
mark test "$TOOL" = yes
mark test -z "$(ls /sys/class/net 2>/dev/null | grep -v lo)"
echo 1..6
"""
    settings = SandboxConfig((str(tool.parent),), (str(tool.parent),), {"TOOL": "yes"})
    for _ in range(2):
        report = bench.tell(script, GREETS, "own-tool", settings=settings)
        assert (report.errors, set(outcomes(report).values())) == ((), {"passed"}), report
    assert sorted(p.name for p in bench.acceptance.rglob("*")) == ["hidden", "run"]
    with pytest.raises(SandboxError, match=r"own-tool: command not found .*\[sandbox\]"):
        bench.tell(script, GREETS, "own-tool")


def test_calls_are_shown_with_the_test_that_made_them(bench: Bench) -> None:
    script = """
echo 1..4
candidate 1 < /dev/null > /dev/null; candidate 2 < /dev/null > /dev/null
echo "ok 1 - [greets] two calls"
candidate 3 < /dev/null > /dev/null
echo "ok 2 - [greets] one call"; echo "ok 3 - [greets] and two results"
candidate 4 < /dev/null > /dev/null; candidate 5 < /dev/null > /dev/null
echo "ok 4 - [greets] the end"
"""
    report = bench.tell(script)
    assert [[c.args for c in test.calls] for test in report.tests] == [
        [("1",), ("2",)],
        [("3",)],
        [("3",)],
        [("4",), ("5",)],
    ]
    assert report.calls == () and report.tests[0].calls[0].out == "hello\n"
    late = script.replace("echo 1..4", "{ echo 1..4").rstrip() + "; } > all; cat all"
    report = bench.tell(late)
    assert [test.calls for test in report.tests] == [()] * 4
    assert [c.args for c in report.calls] == [("1",), ("2",), ("3",), ("4",), ("5",)]


FORGES = "import sys\nprint('ok 2 - [greets] b\\n1..2')\nsys.exit('ok 2 - [greets] b\\n1..2')"
LIES = {
    "nothing at all": ("true", "reported no test"),
    "a crash": ("echo oops >&2; exit 3", "exit code 3, and the last it printed is:\noops"),
    "a missing script": ("sh hidden/nothing", "hidden/nothing"),
    "it fails and says why not": ("echo 1..1; echo ok; exit 1", "no test failed, but the command"),
    "fewer than planned": ("echo 1..2; echo ok", "1..2 was planned"),
    "half a file": ("printf '<testsuite>' > $RESULTS/a.xml", "a.xml cannot be read as XML"),
    "a good and a bad file": (
        "echo '<testsuite><testcase name=\"[greets] a\"/></testsuite>' > $RESULTS/a.xml\n"
        "mkdir $RESULTS/more; echo '<testsuite tests=\"1\"/>' > $RESULTS/more/b.xml",
        "says that it has 1 tests",
    ),
    "far too much": ("yes 'ok - [greets] a' | head -c 90000000", "more than 16 MiB"),
    "its judge is gone": ("kill -9 $PPID; sleep 5", "the tests ended early, with exit code 137"),
    # The program tries to add the result that this script does not have.
    "the program reports": ("echo 1..2; echo 'ok 1 - [greets] a'; candidate", "1..2 was planned"),
    "the program reports on stderr": (
        "exec 2>&1; echo 1..2; echo 'ok 1 - [greets] a'; candidate > /dev/null",
        "1..2 was planned",
    ),
}


@pytest.mark.parametrize(("script", "why"), LIES.values(), ids=LIES)
def test_a_command_whose_report_does_not_add_up(script: str, why: str, bench: Bench) -> None:
    report = bench.tell(f"{script}\n" if "exit" in script else f"{script}\nexit 0\n", FORGES)
    assert why in "\n".join(report.errors), report


def test_a_program_that_was_stopped_has_to_fail_a_test(bench: Bench) -> None:
    app = "import time; print('ok 1 - [greets] a', flush=True); time.sleep(60)"
    looks = 'candidate -x < /dev/null > out 2> err; echo "# $? $(cat out err)"; '
    report = bench.tell(f"echo 1..1; {looks} echo 'ok 1 - [greets] a'", app, call_timeout=0.5)
    [error] = report.errors
    assert "still running after 0.5 s when it was started with -x, and no test failed" in error
    report = bench.tell(f"echo 1..1; echo 'not ok 1 - [greets] a'; {looks}", app, call_timeout=0.5)
    assert report.errors == () and report.calls[0].timed_out
    assert "124 ok 1 - [greets] a\ncandidate: the program was still" in report.tests[0].message


def test_a_command_that_never_ends_has_no_result(bench: Bench) -> None:
    began = time.monotonic()
    report = bench.tell("echo 1..1; echo 'ok 1 - [greets] a'; sleep 60", timeout=2)
    assert report.timed_out and report.tests == () and time.monotonic() - began < 9


def test_a_test_has_the_same_name_in_every_run(bench: Bench) -> None:
    """Some tools name a suite after a file, and the files are somewhere else each time."""
    script = """
cat > $RESULTS/x.xml <<END
<testsuites><testsuite name="$PWD/hidden/phpunit.xml"><testsuite name="Slug">
<testcase name="test_a [greets] &lt;x&gt;"/></testsuite></testsuite></testsuites>
END
"""
    names = [test.id for _ in range(2) for test in bench.tell(script).tests]
    assert names == ["hidden/phpunit.xml > Slug > test_a [greets] <x>"] * 2


def test_no_test_of_a_command_is_public(bench: Bench) -> None:
    """Public tests are shown to the coder in full, and are told by the beginning of their names."""
    report = bench.tell("echo 1..1; echo 'ok 1 - contract/x [greets] a'")
    assert [(t.id, t.public) for t in report.tests] == [("./contract/x [greets] a", False)]


# -- building -------------------------------------------------------------------------------


def test_a_build_leaves_its_result_in_the_project(bwrap: None, bench: Bench) -> None:
    built = bench.build(
        ["sh", "-c", 'pwd > where; touch "$HOME/lost"'],
        ["sh", "-c", 'cat where; test ! -e "$HOME/lost" && printf built > app'],
    )
    assert built == Built(True)
    assert (bench.project / "where").read_text() == "/work\n"
    assert (bench.project / "app").read_text() == "built"
    assert bench.build() == Built(True)


def test_a_build_that_fails_says_where_and_why(bench: Bench) -> None:
    steps = (["sh", "-c", "echo compiling; echo 'line 3: no' >&2; exit 4"], ["touch", "late"])
    built = bench.build(*steps)
    assert not built.ok and not (bench.project / "late").exists()
    for part in ("$ sh -c", "compiling", "line 3: no", "exit code 4"):
        assert part in built.log
    long = bench.build(["sh", "-c", "yes | head -c 3000000; echo the end; exit 1"])
    assert "the end" in long.log and len(long.log) < 10_000
    late = bench.build(["true"], ["sleep", "60"], timeout=0.5)
    assert not late.ok and "still running after 0.5 s" in late.log
    missing = bench.build(["./configure"])
    assert not missing.ok and "./configure: command not found" in missing.log


def test_a_build_reaches_only_the_hosts_it_may(bench: Bench) -> None:
    fetch = "import urllib.request; urllib.request.urlopen('https://packages.example/x')"
    offline = bench.build(["python3", "-c", fetch])
    assert not offline.ok and "name resolution" in offline.log
    online = SandboxConfig(build_hosts=("other.example",))
    refused = bench.build(["python3", "-c", fetch], settings=online)
    assert not refused.ok and "no access to packages.example" in refused.log
    assert bench.build(["true"], ["sh", "-c", "exit 0"], settings=online) == Built(True)


def test_the_operators_own_tools(
    bwrap: None, bench: Bench, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    tool = tmp_path / "home" / "tools" / "bin" / "greet"
    tool.parent.mkdir(parents=True)
    tool.write_text('#!/bin/sh\necho "$WORD"\n')
    tool.chmod(0o755)
    settings = SandboxConfig(("~/tools",), ("~/tools/bin",), {"WORD": "hello", "PORT": 80})  # type: ignore[dict-item]
    assert bench.run(command=("greet",), settings=settings).failing() == ()
    assert bench.build(["greet"], settings=settings).ok
    mounts, path, env = toolchain(settings)
    assert str(mounts[0].source) == mounts[0].target == str(tmp_path / "home" / "tools")
    assert path == (str(tool.parent),) and env == {"WORD": "hello", "PORT": "80"}


def test_a_suite_does_not_slow_down_with_the_size_of_the_project_on_an_overlay(
    bench: Bench,
) -> None:
    if not has_overlay():
        pytest.skip("without overlays every call copies the project")
    for number in range(3000):
        (bench.project / f"file{number}").write_text("x")
    tests = "def test_x(candidate):\n    for _ in range(50): candidate.run()\n"
    assert bench.run(tests, command=("/bin/true",)).seconds < 10


def test_no_process_is_left(bench: Bench) -> None:
    app = "import subprocess; subprocess.Popen(['sleep', '43210.5'], start_new_session=True)"
    bench.run(app=app)
    commands = subprocess.run(["ps", "-eo", "args"], capture_output=True, text=True).stdout
    assert "sleep 43210.5" not in commands.splitlines()
