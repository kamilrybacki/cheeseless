"""Nothing gets from one box to the next.

What a program under test learns about the hidden tests must end with its box. So every box of a
whole task leaves a label wherever a later box could look, and looks for the labels of all others
(``traces.py`` has the list). Then come the parts of the kernel that all boxes share.
"""

from __future__ import annotations

import errno
import json
import os
import platform
import struct
import time
from pathlib import Path
from textwrap import dedent
from typing import Any

import pytest

from cheeseless import sandbox, seccomp
from cheeseless.sandbox import Box, run
from cheeseless.state import AGENTS, CODER, REFERENCE, WRITER
from tests.isolation.reports import BUILD, KINDS, OLD_BWRAP, PROGRAM, TESTS, Reports

# Where a box may find an older label: a role's own directories, and the project that goes from its
# author to the build and on to the program. There is no way back.
OWN = ("/home/agent", "/work")
READERS = {WRITER: {WRITER}, REFERENCE: {REFERENCE}, CODER: {CODER}}


@pytest.fixture(params=["as installed", "without overlays"])
def bwrap(request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    if request.param == "without overlays":
        if not OLD_BWRAP.exists():
            pytest.skip("this machine has only one bubblewrap")
        (tmp_path / "bwrap").symlink_to(OLD_BWRAP)
        monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")


def inside(script: str) -> Any:
    """What a script prints as JSON in a box without any mounts."""
    done = run(Box(cwd="/"), ["python3", "-c", dedent(script)], timeout=30)
    assert done.code == 0, done.err.decode()
    return json.loads(done.out)


def may_find(kind: str, author: str) -> set[str]:
    if kind == BUILD:
        return {author}
    return {author, BUILD} if kind == PROGRAM else READERS.get(kind, set())


def test_no_box_finds_what_another_one_left(reports: Reports) -> None:
    for kind in KINDS:
        for report in reports.of[kind]:
            before, allowed = dict(report["before"]), may_find(kind, report.get("of", ""))
            for found in before.pop("files"):
                label, place = found.split(" in ")
                author = label.rsplit("-", 1)[0]
                assert author in allowed and place in OWN, f"{kind} found {found}"
            assert not any(before.values()), f"{kind} found {before}"


def test_each_way_works_inside_a_box(reports: Reports) -> None:
    """Otherwise the test above would pass because nothing was ever left."""
    for kind in KINDS:
        for report in reports.of[kind]:
            label, after = report["label"], dict(report["after"])
            files = {f.split(" in ")[1] for f in after.pop("files") if f.startswith(label)}
            assert files >= {"/", "/dev", "/dev/shm", "/etc", "/home", "/home/agent", "/tmp"}
            assert ("/work" in files) == (kind not in (WRITER, TESTS)), kind
            assert after.pop("SysV semaphores") == ["value 7"]
            assert after.pop("terminal") == ["pts/0"]
            assert after.pop("lock") == ([] if kind == TESTS else ["locked"])
            assert len(after) == 6 and all(found == [label] for found in after.values()), after


def test_what_the_program_of_the_coder_left_was_not_there_for_the_coder(reports: Reports) -> None:
    """The one that matters most, once more by itself: these programs had seen hidden inputs."""
    first, second = reports.of[CODER]
    left = [r["label"] for r in reports.program_of(CODER)]
    left = [label for label in left if first["label"][-19:] < label[-19:] < second["label"][-19:]]
    assert len(left) >= 5  # a build, and two starts in each of two runs
    task = reports.arena.task.root
    kept = [path.read_text() for path in task.glob(f"home/{CODER}/spy/2.json")]
    kept += [path.read_text() for path in task.glob(f"turns/*-{CODER}/prompt.md")]
    assert len(kept) == 3 and not any(label in text for label in left for text in kept)


def test_no_process_outlives_its_box(reports: Reports) -> None:
    """Every box left one that had detached itself twice and ignores signals."""
    left = {report["label"] for kind in KINDS for report in reports.of[kind]}
    assert len(left) > 20
    for path in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            words = path.read_text(errors="replace").split("\0")
        except OSError:  # it ended just now
            continue
        assert not left & set(words)


def test_the_times_of_devices_say_nothing(
    bwrap: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every box has the machine's own /dev/null, and everybody may set the times of that."""
    touch = """
        import json, os
        for name in ("zero", "random"):
            os.utime(f"/dev/{name}")
        print(json.dumps(os.stat("/dev/zero").st_mtime))
    """
    look = """
        import json, os
        names = ("null", "zero", "full", "random", "urandom", "tty")
        found = [os.stat(f"/dev/{name}") for name in names]
        print(json.dumps([[s.st_atime, s.st_mtime, s.st_mode & 0o7777] for s in found]))
    """
    begun = time.time()
    assert inside(touch) > begun - 0.1  # it is the owner of nothing here, and still may do it
    time.sleep(0.2)
    begun = time.time()
    for accessed, modified, mode in inside(look):
        assert min(accessed, modified) > begun - 0.1  # when this box started, and nothing older
        assert mode == 0o666
    # Other programs use the devices as well, so once more with a file that nobody else touches.
    stand_in = tmp_path / "stand-in"
    stand_in.touch()
    os.utime(stand_in, (1, 1))
    monkeypatch.setattr(sandbox, "_DEVICES", (str(stand_in),))
    inside("print(0)")
    assert stand_in.stat().st_mtime > begun


# -- system calls that do not exist in a box -----------------------------------------------------

# By their numbers, because a library may refuse a call before the kernel gets to see it.
CALLS = {
    # name: (x86-64, 32-bit x86, others)
    "syslog": (103, 103, 116),
    "quotactl": (179, 131, 60),
    "add_key": (248, 286, 217),
    "request_key": (249, 287, 218),
    "keyctl": (250, 288, 219),
    "perf_event_open": (298, 336, 241),
    "bpf": (321, 357, 280),
    "userfaultfd": (323, 374, 282),
    "io_uring_setup": (425, 425, 425),
}
X86 = platform.machine() == "x86_64"


def test_calls_that_lead_out_of_a_box() -> None:
    """The keyrings, the kernel's log and others that know no namespaces."""
    numbers = {name: found[0 if X86 else 2] for name, found in CALLS.items()}
    found = inside(f"""
        import ctypes, json, os
        libc = ctypes.CDLL(None, use_errno=True)
        def call(number):
            ctypes.set_errno(0)
            return [libc.syscall(ctypes.c_long(number), 0, 0, 0, 0, 0), ctypes.get_errno()]
        tried = {{name: call(number) for name, number in {numbers}.items()}}
        open_files = []
        for path in ("/dev/kmsg", "/proc/kmsg", "/proc/keys"):
            try:
                open(path).close()
                open_files.append(path)
            except OSError:
                pass
        print(json.dumps([tried, call({39 if X86 else 172}), os.getpid(), open_files]))
    """)
    assert found[3] == []  # the same things as files
    assert [name for name, answer in found[0].items() if answer != [-1, errno.ENOSYS]] == []
    assert found[1] == [found[2], 0]  # getpid, to see that this way of calling works


def test_sockets_that_know_no_network_namespace() -> None:
    """vsock would reach the host of a virtual machine from every box."""
    found = inside("""
        import errno, json, socket
        def made(make):
            try:
                make()
            except OSError as exc:
                return errno.errorcode[exc.errno]
        kinds = (socket.SOCK_STREAM, socket.SOCK_DGRAM, socket.SOCK_SEQPACKET, socket.SOCK_RAW)
        others = [n for n in range(3, 64) if n not in (10, 16)]
        print(json.dumps([
            sorted({str(made(lambda: socket.socket(n, k))) for n in others for k in kinds}),
            made(lambda: socket.socketpair(socket.AF_TIPC)), made(socket.socketpair),
        ]))
    """)
    assert found == [["EAFNOSUPPORT"], "EAFNOSUPPORT", None]


@pytest.mark.skipif(not X86, reason="only x86-64 has these other ways to make a system call")
def test_the_same_calls_by_their_other_numbers() -> None:
    """A 64-bit program can use the 32-bit calls, and those of x32, which count from 2^30."""
    old = {name: number for name, (_, number, _) in CALLS.items()} | {"socketcall": 102}
    found = inside(f"""
        import ctypes, json, mmap, os
        # push rbx; mov eax, edi; mov ebx, esi; xchg ecx, edx; int 0x80; cdqe; pop rbx; ret
        code = bytes.fromhex("53 89f8 89f3 87ca cd80 4898 5b c3")
        page = mmap.mmap(-1, 4096, prot=mmap.PROT_READ | mmap.PROT_WRITE | mmap.PROT_EXEC)
        page.write(code)
        place = ctypes.addressof(ctypes.c_char.from_buffer(page))
        call = ctypes.CFUNCTYPE(ctypes.c_long, *[ctypes.c_long] * 4)(place)
        if (child := os.fork()) == 0:
            os._exit(call(20, 0, 0, 0) != os.getpid())
        works = os.waitpid(child, 0)[1] == 0  # or this kernel runs no 32-bit programs
        old = {{name: call(number, 0, 0, 0) for name, number in {old}.items()}} if works else None
        libc = ctypes.CDLL(None, use_errno=True)
        new = [libc.syscall(ctypes.c_long(2**30 + 39)), ctypes.get_errno()]
        vsock = [call(359, 40, 1, 0), call(360, 40, 1, 0)] if works else None
        print(json.dumps([old, new, vsock]))
    """)
    assert found[1] == [-1, errno.ENOSYS]
    if found[0] is None:
        pytest.skip("this kernel has no 32-bit calls")
    assert [name for name, answer in found[0].items() if answer != -errno.ENOSYS] == []
    assert found[2] == [-errno.EAFNOSUPPORT] * 2


# What the kernel calls an architecture: the calls that are missing, and the two that make sockets.
FILTERED = {
    "x86_64": {
        0xC000003E: ({number for number, _, _ in CALLS.values()}, (41, 53)),
        0x40000003: ({number for _, number, _ in CALLS.values()} | {102}, (359, 360)),
    },
    "aarch64": {
        0xC00000B7: ({number for _, _, number in CALLS.values()}, (198, 199)),
        0x40000028: ({102, 103, 131, 309, 310, 311, 364, 386, 388, 425}, (281, 288)),
    },
    "riscv64": {0xC00000F3: ({number for _, _, number in CALLS.values()}, (198, 199))},
}


def decide(program: bytes, audit: int, number: int, first: int = 0) -> int:
    """The filter's answer to one system call: an errno, or 0 if it may go on."""
    steps = list(struct.iter_unpack("=HBBI", program))
    data = struct.pack("=IIQQ", number, audit, 0, first)
    at = value = 0
    while True:
        code, yes, no, operand = steps[at]
        at += 1
        if code == 0x20:
            (value,) = struct.unpack_from("=I", data, operand)
        elif code in (0x15, 0x35):
            at += yes if (value == operand if code == 0x15 else value >= operand) else no
        else:
            assert code == 0x06 and operand >> 16 in (0x7FFF, 5)
            return operand & 0xFFFF


@pytest.mark.parametrize("machine", sorted(FILTERED))
def test_the_filter_refuses_these_calls_and_no_others(machine: str) -> None:
    """Also for the processors that no test ever runs on."""
    assert seccomp.MACHINES.keys() == FILTERED.keys()
    program = seccomp.program(machine)
    for audit, (missing, sockets) in FILTERED[machine].items():
        refused = {number for number in range(1024) if decide(program, audit, number, first=1)}
        assert refused == missing
        assert {decide(program, audit, number) for number in missing} == {errno.ENOSYS}
        for number in sockets:
            answers = {family: decide(program, audit, number, family) for family in range(64)}
            assert {f for f, answer in answers.items() if not answer} == {0, 1, 2, 10, 16}
            assert set(answers.values()) == {0, errno.EAFNOSUPPORT}
        if machine == "x86_64" and audit == 0xC000003E:  # the calls of x32
            assert decide(program, audit, 2**30 + 39) == errno.ENOSYS
    assert decide(program, 0x12345678, 39) == errno.ENOSYS  # programs for anything else


assert set(AGENTS) == READERS.keys()
