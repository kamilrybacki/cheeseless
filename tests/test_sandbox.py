"""Boxes: what gets in, what comes out, and that nothing is left behind. Real bubblewrap."""

from __future__ import annotations

import os
import random
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Literal

import pytest

from cheeseless.sandbox import (
    HOME,
    NOT_FOUND,
    WORK,
    Box,
    Mount,
    NotStarted,
    Process,
    SandboxError,
    has_overlay,
    interpreter,
    run,
)

WITHOUT_OVERLAYS = Path("/usr/bin/bwrap.090")  # the build that Ubuntu 24.04 has
EMPTY = Box(cwd="/")
MODES: tuple[Literal["ro", "rw", "scratch"], ...] = ("ro", "rw", "scratch")


@pytest.fixture(autouse=True)
def nothing_left_behind(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """For every test here: no file, descriptor, thread or child outlives the boxes it ran."""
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


@pytest.fixture(params=["as installed", "without overlays"])
def bwrap(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[None]:
    """Both kinds of bubblewrap. What it can do is remembered per process, so start afresh."""
    if request.param == "without overlays":
        if not WITHOUT_OVERLAYS.exists():
            pytest.skip("this machine has only one bubblewrap")
        use_bwrap(tmp_path, monkeypatch).symlink_to(WITHOUT_OVERLAYS)
    has_overlay.cache_clear()
    yield
    has_overlay.cache_clear()


def use_bwrap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Where to put the bwrap that this test wants to be found."""
    folder = tmp_path / "bin"
    folder.mkdir()
    monkeypatch.setenv("PATH", f"{folder}:{os.environ['PATH']}")
    return folder / "bwrap"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    folder = tmp_path / "a project, with: odd\\characters"
    (folder / "data" / "deep").mkdir(parents=True)
    (folder / "text").write_text("before\n")
    (folder / "text").chmod(0o644)
    (folder / "data" / "deep" / "file").write_text("deep\n")
    (folder / "run.sh").write_text("#!/bin/sh\necho ran\n")
    (folder / "run.sh").chmod(0o755)
    (folder / "link").symlink_to("text")
    os.utime(folder / "text", (1_000_000_000, 1_000_000_000))
    return folder


def contents(folder: Path) -> dict[str, str]:
    files = (p for p in folder.rglob("*") if p.is_file())
    return {str(p.relative_to(folder)): p.read_text() for p in files}


def sh(script: str, *args: str) -> list[str]:
    return ["/bin/sh", "-c", script, "sh", *args]


def endless_sleep() -> list[str]:
    """A command that is easy to find again among all processes."""
    return ["sleep", f"{random.uniform(10_000, 90_000):.6f}"]


def until(done: Callable[[], bool]) -> bool:
    deadline = time.monotonic() + 10
    while not done() and time.monotonic() < deadline:
        time.sleep(0.01)
    return done()


def running(command: list[str]) -> list[str]:
    found = []
    for path in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            line = path.read_bytes().decode(errors="replace").replace("\0", " ")
        except OSError:  # it ended just now
            continue
        if " ".join(command) in line:
            found.append(line)
    return found


# -- a command and its result --------------------------------------------------------------


def test_input_output_and_exit_code(bwrap: None) -> None:
    done = run(EMPTY, sh("cat; echo trouble >&2; exit 7"), stdin=b"in\0\xff", timeout=10)
    assert (done.code, done.out, done.err) == (7, b"in\0\xff", b"trouble\n")
    assert not done.timed_out and not done.flooded


def test_a_lot_of_input_and_output() -> None:
    data = random.randbytes(700_000)
    assert run(EMPTY, ["cat"], stdin=data, timeout=20).out == data
    assert len(run(EMPTY, sh("yes | head -c 5000000"), timeout=20).out) == 5_000_000


@pytest.mark.parametrize("script", ["exit 3", "exec 0<&-; sleep 0.1; exit 3"])
def test_input_that_nobody_reads(script: str) -> None:
    assert run(EMPTY, sh(script), stdin=b"x" * 500_000, timeout=20).code == 3


def test_a_signal_is_an_exit_code() -> None:
    assert run(EMPTY, sh("kill -9 $$"), timeout=10).code == 137


def test_a_command_that_cannot_start_is_an_exit_code(bwrap: None, project: Path) -> None:
    box = Box((Mount(project, WORK),))
    assert run(box, ["nope"], timeout=10).err == b"nope: command not found\n"
    for command, reason in (
        (["nope"], b"command not found"),
        (["./text"], b"Permission denied"),
        (["true", "x" * 200_000], b"Argument list too long"),
        (["true", "nul\0byte"], b"null byte"),
        (["true", "\ud800"], b"surrogates not allowed"),
    ):
        done = run(box, command, timeout=10)
        assert done.code == NOT_FOUND and reason in done.err, command


def test_stopped_at_the_timeout_with_everything_it_started(bwrap: None) -> None:
    command = endless_sleep()
    began = time.monotonic()
    done = run(EMPTY, sh('echo begun; "$@" & "$@"', *command), timeout=0.3)
    assert done.timed_out and done.out == b"begun\n"
    assert time.monotonic() - began < 3
    assert running(command) == []


def test_closing_its_output_does_not_hide_a_command_from_the_timeout() -> None:
    assert run(EMPTY, sh("exec 1>&- 2>&-; sleep 60"), timeout=0.3).timed_out


def test_endless_output_is_stopped_long_before_the_timeout() -> None:
    began = time.monotonic()
    done = run(EMPTY, ["yes"], timeout=60)
    assert done.flooded and not done.timed_out and time.monotonic() - began < 20
    assert run(EMPTY, sh("yes >&2"), timeout=60, limit=1000).flooded
    assert not run(EMPTY, ["echo", "short"], timeout=60, limit=6).flooded


def test_a_daemon_ends_with_its_command_even_if_it_holds_the_output(bwrap: None) -> None:
    command = endless_sleep()
    began = time.monotonic()
    done = run(EMPTY, sh('setsid "$@" & echo started', *command), timeout=30)
    assert (done.code, done.out, done.timed_out) == (0, b"started\n", False)
    assert time.monotonic() - began < 5
    assert running(command) == []


def test_nothing_writes_any_more_once_run_has_returned(bwrap: None, tmp_path: Path) -> None:
    """A build's daemon would change the files under the feet of whoever reads the result."""
    busy = """
import os
for _ in range(3):
    if os.fork() == 0:
        os.setsid()
        for fd in range(3):
            os.close(fd)
        me = str(os.getpid())
        log = open(me, "ab", buffering=0)
        while True:
            log.write(b"x")
            os.close(os.open(me + "-new", os.O_CREAT))
            os.unlink(me + "-new")
"""
    for mode in MODES[1:]:
        for number in range(10):
            folder = tmp_path / f"{mode}{number}"
            folder.mkdir()
            run(Box((Mount(folder, WORK, mode),)), ["python3", "-c", busy], timeout=10)
            before = contents(folder)
            time.sleep(0.002)
            assert contents(folder) == before


def test_a_box_that_is_killed_while_it_starts_leaves_no_orphan(bwrap: None) -> None:
    command = endless_sleep()
    for number in range(60):
        with Process(EMPTY, command):
            time.sleep(number / 60 * 0.008)
    assert running(command) == []


@pytest.mark.parametrize("number", [signal.SIGINT, signal.SIGTERM, signal.SIGKILL])
def test_a_box_ends_with_the_process_that_started_it(number: signal.Signals) -> None:
    command = endless_sleep()
    script = f"from cheeseless.sandbox import *; run(Box(cwd='/'), {command}, timeout=60)"
    with subprocess.Popen([sys.executable, "-c", script], stderr=subprocess.DEVNULL) as host:
        assert until(lambda: any(line.startswith("sleep") for line in running(command)))
        host.send_signal(number)
    assert until(lambda: not running(command))


# -- mounts --------------------------------------------------------------------------------


def test_scratch_can_be_changed_at_will_and_is_thrown_away(bwrap: None, project: Path) -> None:
    before = contents(project)
    box = Box((Mount(project, WORK, "scratch"),))
    script = """
stat -c '%Y %a' text; ./run.sh; cat link
echo after >> text; rm run.sh; rm -r data; mkdir data; echo new > data/new; ln -sf data link
mv text moved; chmod 700 moved; cat moved; ls -A . data link/
"""
    first, second = (run(box, sh(script), timeout=10) for _ in range(2))
    assert first.err == b"" and first.code == 0
    assert first.out.decode().split("\n") == [
        *("1000000000 644", "ran", "before", "before", "after"),
        *(".:", "data", "link", "moved", "", "data:", "new", "", "link/:", "new", ""),
    ]
    assert second == first
    assert contents(project) == before


def test_files_nobody_may_touch_do_not_get_in_the_way(bwrap: None, project: Path) -> None:
    box = Box((Mount(project, WORK, "scratch"),))
    script = "mkdir -p shut/in && touch shut/in/f && chmod 0 shut/in/f shut/in shut data/deep"
    assert run(box, sh(script), timeout=10).code == 0


def test_rw_stays_and_ro_cannot_be_written(project: Path) -> None:
    script = sh("echo after > text")
    denied = run(Box((Mount(project, WORK),)), script, timeout=10)
    assert denied.code != 0 and b"Read-only" in denied.err
    assert run(Box((Mount(project, WORK, "rw"),)), script, timeout=10).code == 0
    assert (project / "text").read_text() == "after\n"


def test_the_same_places_in_every_box(bwrap: None, project: Path) -> None:
    script = 'pwd; id -un; echo "$HOME"; cd && touch file && pwd; echo "$PATH"; hostname'
    box = Box((Mount(project, WORK, "scratch"),), path=("/opt/tool/bin",))
    assert run(box, sh(script), timeout=10).out.decode().split("\n") == [
        *(WORK, "agent", HOME, HOME, "/opt/tool/bin:/usr/local/bin:/usr/bin:/bin", "box", ""),
    ]


# -- what stays outside --------------------------------------------------------------------


def test_no_trace_of_the_host_inside(
    bwrap: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("CHEESELESS_CANARY", "canary-of-the-host")
    look = "env; cat /proc/*/environ /proc/*/cmdline; ls -a / /home /tmp /etc /run /var /mnt"
    seen = run(EMPTY, sh(look), timeout=10).out
    assert b"HOME=/home/agent" in seen
    assert b"canary-of-the-host" not in seen
    assert os.uname().nodename.encode() not in seen.split()
    with (tmp_path / "open").open("w") as handle:
        os.set_inheritable(handle.fileno(), True)
        descriptors = run(EMPTY, sh("readlink /proc/$$/fd/*"), timeout=10).out.decode()
    assert [line[:5] for line in descriptors.splitlines()] == ["pipe:"] * 3


def test_no_network_and_no_privileges(bwrap: None) -> None:
    with socket.create_server(("127.0.0.1", 0)) as listener:
        port = listener.getsockname()[1]
        connect = f"import socket; socket.create_connection(('127.0.0.1', {port}), 2)"
        assert b"refused" in run(EMPTY, ["python3", "-c", connect], timeout=10).err
    interfaces = run(EMPTY, sh("tail -n +3 /proc/net/dev"), timeout=10).out.decode()
    assert [line.split(":")[0].strip() for line in interfaces.splitlines()] == ["lo"]
    assert b"CapBnd:\t0000000000000000" in run(EMPTY, sh("cat /proc/self/status"), timeout=10).out
    assert run(EMPTY, ["unshare", "-U", "true"], timeout=10).code != 0


def test_a_variable_for_the_box_does_nothing_outside_of_it(bwrap: None, tmp_path: Path) -> None:
    """The contract names variables. LD_PRELOAD would run the project's code on the host."""
    host = tmp_path / "written by the loader"
    host.mkdir()
    env = {"LD_DEBUG": "files", "LD_DEBUG_OUTPUT": f"{host}/log"}
    assert run(Box(env=env, cwd="/"), ["true"], timeout=10).code == 0
    assert list(host.iterdir()) == []


def test_a_variable_cannot_smuggle_in_a_mount(tmp_path: Path) -> None:
    env = {"X": f"value\0--bind\0{tmp_path}\0/stolen"}
    done = run(Box(env=env, cwd="/"), ["ls", "/stolen"], timeout=10)
    assert done.code == NOT_FOUND and b"NUL byte" in done.err


def test_secrets_are_not_in_a_command_line_that_everybody_can_read() -> None:
    command = endless_sleep()
    lines: list[str] = []
    with Process(Box(env={"KEY": "secret-value"}, cwd="/"), command):
        assert until(lambda: bool(running(command)))
        lines = running(command)
    assert lines and not any("secret-value" in line for line in lines)


def test_the_interpreter_is_found_through_links_and_brings_only_what_it_needs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """uv reaches its Pythons through links to directories. And a Python in ~/.local lives next
    to ~/.local/state, where the hidden tests are."""
    (tmp_path / "real").mkdir()
    (tmp_path / "real" / "python").symlink_to(sys.executable)
    (tmp_path / "link").symlink_to("real")
    monkeypatch.setattr(sys, "executable", str(tmp_path / "link" / "python"))
    python, mounts = interpreter()
    assert run(Box(mounts, cwd="/"), [python, "-c", "print(1)"], timeout=20).out == b"1\n"
    local = tmp_path / ".local"
    (local / "bin").mkdir(parents=True)
    (local / "bin" / "python3").touch()
    monkeypatch.setattr(sys, "executable", str(local / "bin" / "python3"))
    assert {mount.source for mount in interpreter()[1]} == {local / "bin", local / "lib"}


# -- a broken machine ----------------------------------------------------------------------


def test_a_box_that_cannot_start_is_an_error_and_not_a_result(bwrap: None, tmp_path: Path) -> None:
    for mode in MODES:
        box = Box((Mount(tmp_path / "missing", WORK, mode),))
        with pytest.raises(SandboxError, match="missing"):
            run(box, ["true"], timeout=10)
    with pytest.raises(NotStarted), Process(EMPTY, ["nope"]) as process:
        assert process.popen.stderr
        process.finish(err=process.popen.stderr.read())


@pytest.mark.parametrize(
    ("script", "message"),
    [
        ('echo "bwrap: Unknown option --json-status-fd" >&2; exit 1', "Unknown option"),
        ('echo "bwrap: setting up uid map: Permission denied" >&2; exit 1', "uid map"),
        ("exit 1", "no explanation"),
        ("kill -9 $$", "no explanation"),
    ],
)
def test_a_broken_bubblewrap(
    script: str, message: str, project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    broken = use_bwrap(tmp_path, monkeypatch)
    broken.write_text(f"#!/bin/sh\n{script}\n")
    broken.chmod(0o755)
    has_overlay.cache_clear()
    try:
        for mode in MODES:
            with pytest.raises(SandboxError, match=message):
                run(Box((Mount(project, WORK, mode),)), ["true"], timeout=10)
    finally:
        has_overlay.cache_clear()


def test_no_bubblewrap(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(SandboxError, match="apt install bubblewrap"):
        run(EMPTY, ["true"], timeout=10)
