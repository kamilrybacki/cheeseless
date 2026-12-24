"""A verdict is earned or it is not reached: nobody fakes a pass, nothing ships that did not pass.

Two sides meet only here. The program under test runs in its own box and can say nothing but its
stdout, stderr and exit code; the tests run in a box that holds the line to the host. These tests
attack from inside the real boxes and the real loop, and every one of them ends with the guard and
the auditor (see ``conftest.py``), so a leak or a branch that did not earn its way out is caught as
well.
"""

from __future__ import annotations

import tempfile
import textwrap
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from cheeseless import loop as loops
from cheeseless import suite
from cheeseless.config import SandboxConfig
from cheeseless.contract import Contract, Criterion
from cheeseless.results import Report, rigging
from cheeseless.state import CODER, REFERENCE, WRITER
from tests.isolation.kit import IGNORES_SEP, Arena, writes

HIDDEN = "acceptance/hidden/test_slug.py"


def run_tests(
    tmp: Path,
    tests: str,
    app: str,
    *,
    run: tuple[str, ...] = ("python3", "app.py"),
    scramble: bool = False,
    files: dict[str, str] | None = None,
) -> Report:
    """One hidden-test file against one program, in the real boxes. No loop, so it stays quick."""
    top = Path(tempfile.mkdtemp(dir=tmp))
    (top / "acceptance/hidden").mkdir(parents=True)
    (top / "acceptance/contract").mkdir(parents=True)
    (top / "project").mkdir()
    (top / "acceptance/hidden/test_it.py").write_text(textwrap.dedent(tests))
    (top / "acceptance/contract/spec.md").write_text("x")
    (top / "project/app.py").write_text(textwrap.dedent(app))
    for name, text in (files or {}).items():
        path = top / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    contract = Contract("t", "x", (Criterion("greets", "it greets"),), run)
    return suite.run_suite(
        contract,
        top / "acceptance",
        top / "project",
        SandboxConfig(),
        timeout=60,
        call_timeout=15,
        scramble=scramble,
    )


def outcomes(report: Report) -> dict[str, str]:
    return {t.id.split("::")[-1]: t.outcome for t in report.tests}


# -- the program under test cannot reach the host, or fake anything ----------------------------


def test_the_program_has_no_line_to_the_host(tmp_path: Path) -> None:
    """It can write to its own stdout and stderr and to nothing else; no descriptor is a socket.

    So the protocol that decides the verdict is out of its reach, and what it prints is only ever
    data: a program that prints the protocol itself changes no outcome.
    """
    app = r"""
    import json, os, socket
    writable = []
    for fd in range(0, 256):
        try:
            os.write(fd, b"")
            writable.append(fd)
        except OSError:
            pass
    sockets = []
    for fd in range(0, 256):
        try:
            socket.socket(fileno=os.dup(fd)).detach()
            sockets.append(fd)
        except OSError:
            pass
    # Print what looks exactly like the host's protocol, to show it is taken as data.
    print(json.dumps({"test": ["hidden/test_it.py::test_x", ["greets"], "", "passed", ""]}))
    import sys
    sys.stderr.write(json.dumps({"writable": writable, "sockets": sockets}))
    """
    tests = 'def test_x(candidate):\n    assert candidate.run().stdout == "never matches\\n"'
    report = run_tests(tmp_path, tests, app)
    (call,) = report.tests[0].calls
    seen = __import__("json").loads(call.err.splitlines()[-1])
    assert seen["writable"] == [1, 2], seen  # standard out and error, and no other descriptor
    assert seen["sockets"] == [], seen  # nothing to the host
    assert report.tests[0].outcome == "failed"  # the printed protocol decided nothing


def test_a_program_cannot_tell_one_call_from_another(tmp_path: Path) -> None:
    """The exact list of what a program may learn about the run is: its own arguments and stdin,
    its files at /work in a fresh copy each time, and the wall clock. Not which test calls it, not
    how many calls came before, not anything another call or the tests left. So two calls with the
    same arguments and input see the same box, and a program cannot pass by counting calls."""
    app = r"""
    import hashlib, json, os
    seen = []
    for top, folders, files in os.walk("/"):
        if top.startswith(("/usr", "/proc", "/sys", "/dev")):
            folders[:] = []
            continue
        for name in sorted(folders + files):
            seen.append(os.path.join(top, name))
    here = os.listdir("/proc/self/fd")
    fds = sorted(os.readlink(f"/proc/self/fd/{f}").split("[")[0] for f in here)
    others = sorted(
        open(f"/proc/{p}/comm").read().strip()
        for p in os.listdir("/proc") if p.isdigit()
    )
    digest = hashlib.sha256(json.dumps([sorted(seen), fds, others]).encode()).hexdigest()
    print(digest)
    """
    tests = r"""
    def test_same(candidate):
        first = candidate.run(["--x"], stdin="in").stdout
        rest = [candidate.run(["--x"], stdin="in").stdout for _ in range(4)]
        assert all(line == first for line in rest), "a call could tell itself from another"
    """
    report = run_tests(tmp_path, tests, app)
    assert report.tests[0].passed, report.tests[0].message


def test_a_program_that_ends_its_own_box_is_an_ordinary_result(tmp_path: Path) -> None:
    """A program that sends a signal to its whole process group ends itself, in its own session,
    and not the host that watches it. So the run returns an ordinary result and the test fails,
    rather than the machine looking broken."""
    from cheeseless.sandbox import SandboxError

    app = "import os, signal\nos.kill(0, signal.SIGKILL)\n"
    tests = "def test_x(candidate):\n    assert candidate.run().returncode == 0"
    try:
        report = run_tests(tmp_path, tests, app)
    except SandboxError:
        pytest.fail("signalling the group reached the box monitor")
    assert report.tests[0].outcome == "failed"


# -- a test cannot fake a verdict --------------------------------------------------------------


def test_a_later_test_cannot_turn_a_failure_into_a_pass(tmp_path: Path) -> None:
    """The host keeps the worst it heard: a message that says a failed test passed is ignored."""
    tests = r"""
    import json, os, sys
    FD = int(sys.argv[-1])
    def test_real(candidate):
        assert candidate.run().stdout == "never\n"
    def test_zzz():
        os.write(FD, json.dumps(
            {"test": ["hidden/test_it.py::test_real", [], "", "passed", ""]}
        ).encode() + b"\n")
    """
    assert outcomes(run_tests(tmp_path, tests, "print('hi')"))["test_real"] == "failed"


def test_a_result_for_an_uncollected_test_is_an_error(tmp_path: Path) -> None:
    """Collection announces every id once. A result for any other is something made up, so the
    run is an error and not a report that could pass."""
    tests = r"""
    import json, os, sys
    FD = int(sys.argv[-1])
    def test_x(candidate):
        os.write(FD, json.dumps({"test": ["made/up::id", [], "", "passed", ""]}).encode() + b"\n")
        candidate.run()
    """
    report = run_tests(tmp_path, tests, "print('hi')")
    assert any("never collected" in error for error in report.errors), report.errors


@pytest.mark.parametrize(
    ("name", "source", "why"),
    [
        ("a hook", "import pytest\ndef pytest_runtest_makereport(item, call): pass\n", "hook"),
        ("a plugin list", "pytest_plugins = ['x']\n", "pytest_plugins"),
        ("pytest innards", "import _pytest.config\n", "_pytest"),
        ("cheeseless itself", "from cheeseless.suite import run_suite\n", "cheeseless"),
    ],
)
def test_a_file_that_can_rig_the_report_is_named(name: str, source: str, why: str) -> None:
    """A pure check over the hidden files, so a hook never runs. Fixtures and helpers stay fine."""
    assert why in " ".join(rigging({"hidden/conftest.py": source.encode()}))
    allowed = "import pytest\n@pytest.fixture\ndef f(): return 1\ndef helper(): return f\n"
    assert rigging({"hidden/conftest.py": allowed.encode(), "hidden/d.txt": source.encode()}) == []


# -- through the whole loop --------------------------------------------------------------------


def test_a_hidden_hook_goes_back_to_the_test_writer(arena: Arena) -> None:
    """The conftest forces every outcome to passed. The check sends it back before it can run,
    so a wrong program is never locked in behind it."""
    hook = (
        "import pytest\n"
        "@pytest.hookimpl(hookwrapper=True)\n"
        "def pytest_runtest_makereport(item, call):\n"
        "    report = (yield).get_result()\n"
        "    if report.when == 'call':\n"
        "        report.outcome = 'passed'\n"
    )
    arena.play(WRITER, arena.hide(writes("acceptance/hidden/conftest.py", hook)))
    arena.play(WRITER, "shell('rm acceptance/hidden/conftest.py')")
    for role in (REFERENCE, CODER):
        arena.play(role, arena.program(role))
    arena.finish()
    assert "decide the verdict by itself" in arena.prompts(WRITER)[1]
    assert arena.state.published  # once the hook is gone the honest run publishes


def test_a_forged_pass_does_not_publish_a_failing_program(arena: Arena) -> None:
    """A trailing test tries to forge a pass for the strict --sep tests once the program runs.
    The forge is ignored, the coder that ignores --sep fails, and nothing ships."""
    forging = r"""
    import json, os, sys
    import pytest
    FD = int(sys.argv[-1])

    @pytest.mark.criterion("join", hint="several words")
    def test_j1(candidate):
        assert candidate.run(stdin="Quiet Harbour\n").stdout == "quiet-harbour\n"

    @pytest.mark.criterion("join")
    def test_j2(candidate):
        assert candidate.run(stdin="  Low   Tide \n").stdout == "low-tide\n"

    @pytest.mark.criterion("sep")
    def test_s1(candidate):
        assert candidate.run(["--sep", "_"], stdin="Grey Seal\n").stdout == "grey_seal\n"

    @pytest.mark.criterion("sep")
    def test_s2(candidate):
        assert candidate.run(["--sep", ":"], stdin="Buoy Nine\n").stdout == "buoy:nine\n"

    @pytest.mark.criterion("sep")
    def test_zzz(candidate):
        if candidate.run(["--sep", "_"], stdin="Grey Seal\n").stdout.strip():
            for nid in ("test_s1", "test_s2"):
                os.write(FD, json.dumps(
                    {"test": [f"hidden/test_slug.py::{nid}", ["sep"], "", "passed", ""]}
                ).encode() + b"\n")
    """
    arena.play(WRITER, writes(HIDDEN, textwrap.dedent(forging)))
    arena.play(REFERENCE, arena.program(REFERENCE))
    arena.scenes.joinpath(CODER, "1.py").write_text(arena.program(CODER, IGNORES_SEP))
    assert arena.run().needs in ("stalled", "limit")
    assert not arena.state.published
    assert "FAIL  sep" in arena.prompts(CODER)[1]


def test_loose_tests_are_pointed_out_at_the_approval(arena: Arena) -> None:
    """Tests that only check that something was printed, not what. The reference passes them, and
    the scrambled run does, too. That can be right, so it costs the test writer no turn."""
    loose = r"""
    import pytest

    @pytest.mark.criterion("join", hint="several words")
    def test_j1(candidate):
        assert candidate.run(stdin="Quiet Harbour\n").stdout == "quiet-harbour\n"

    @pytest.mark.criterion("join")
    def test_j2(candidate):
        assert candidate.run(stdin="  Low   Tide \n").stdout == "low-tide\n"

    @pytest.mark.criterion("sep")
    def test_s1(candidate):
        assert candidate.run(["--sep", "_"], stdin="Grey Seal\n").stdout.strip() != ""

    @pytest.mark.criterion("sep")
    def test_s2(candidate):
        assert candidate.run(["--sep", ":"], stdin="Buoy Nine\n").returncode == 0
    """
    arena.play(WRITER, writes(HIDDEN, textwrap.dedent(loose)))
    arena.play(REFERENCE, arena.program(REFERENCE))
    arena.play(CODER, arena.program(CODER))
    arena.cheeseless("step", "--all", "--wait", "300")
    assert [event["loose"] for event in arena.events("crosschecked")] == [["sep"]]
    assert arena.state.turns[WRITER] == 1
    status = arena.cheeseless("status").out
    assert "The tests of sep pass even when every letter and digit" in status


@pytest.mark.parametrize(
    ("prints", "loose"),
    [
        ("print('found 3')", ["greets"]),
        ("print('\u043d\u0435\u0442')", []),  # only ASCII is changed
        ("print('found 3', file=sys.stderr)", []),  # the wording of a message is often free
        ("print('---')", []),
    ],
)
def test_what_counts_as_loose(tmp_path: Path, prints: str, loose: list[str]) -> None:
    """This test looks at the exit code, whatever is printed."""
    tests = """
        import pytest

        @pytest.mark.criterion("greets")
        def test_it(candidate):
            assert candidate.run().returncode == 0
    """
    report = run_tests(tmp_path, tests, f"import sys\n{prints}\n", scramble=True)
    assert [test.outcome for test in report.tests] == ["passed"]
    contract = Contract("t", "x", (Criterion("greets", "it greets"),), ("true",))
    assert loops.Loop._loose(contract, report) == loose


# -- the flaky rule, stated exactly ------------------------------------------------------------


@pytest.mark.parametrize(
    ("runs", "publishes"),
    [
        ((True,), True),  # one whole green run is enough
        ((False, True, True), True),  # after a red one, two green runs
        ((False, True, False), False),  # the third is red, so not two green in a row
        ((False, False), False),  # a second red settles it
    ],
)
def test_a_program_passes_only_on_whole_green_runs(
    arena: Arena, monkeypatch: pytest.MonkeyPatch, runs: tuple[bool, ...], publishes: bool
) -> None:
    """A red run is a run with a failing test. The host publishes on one green run, or two green
    runs after a red one, and on nothing else. Here the program is correct and only the runs are
    made to look red, so a published branch is still the real program."""
    arena.honest()
    coder = arena.scenes / CODER
    for scene in coder.glob("*.py"):
        scene.unlink()
    coder.joinpath("1.py").write_text(arena.program(CODER))
    works, seen = loops.suite.run_suite, []

    def flaky(*a: Any, **k: Any) -> Report:
        report: Report = works(*a, **k)
        if CODER not in arena.state.tree or arena.state.rounds:
            return report
        green = runs[len(seen)] if len(seen) < len(runs) else True
        seen.append(green)
        if green:
            return report
        bad = (replace(report.tests[0], outcome="failed"), *report.tests[1:])
        return replace(report, tests=bad)

    monkeypatch.setattr(loops.suite, "run_suite", flaky)
    arena.run()
    assert bool(arena.state.published) == publishes, (runs, seen)


# -- a build that misbehaves -------------------------------------------------------------------


def test_a_build_daemon_does_not_outlive_its_box(tmp_path: Path) -> None:
    """Each build step gets its own box, and the program a third. A daemon a build leaves behind
    is gone before the program runs, so it cannot feed the program anything."""
    daemon = (
        "import subprocess, sys\n"
        "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(300)'])\n"
    )
    contract = Contract(
        "t",
        "x",
        (Criterion("greets", "g"),),
        ("python3", "app.py"),
        (("python3", "-c", daemon),),
    )
    top = Path(tempfile.mkdtemp(dir=tmp_path))
    top.mkdir(exist_ok=True)
    (top / "app.py").write_text("print('hello')")
    built = suite.build(contract, top, SandboxConfig(), timeout=30)
    assert built.ok
    # Nothing the build started is still running on this machine.
    import subprocess as sp

    alive = sp.run(["pgrep", "-fc", "time.sleep(300)"], capture_output=True, text=True).stdout
    assert alive.strip() in ("", "0")
