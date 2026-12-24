"""What is in each kind of box: these things and no others.

A search for leaks finds the leaks that somebody thought of. These lists say what may be there, so
that a new mount, variable, device or open file fails until somebody has added it here on purpose.
Every box of one finished task is held against them, see ``reports.py``.
"""

from __future__ import annotations

import json
import os
import re
import sys
from fnmatch import fnmatch
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path
from typing import Any

import pytest

import cheeseless
from cheeseless.config import SandboxConfig
from cheeseless.contract import Contract, Criterion
from cheeseless.state import AGENTS, CODER, REFERENCE, WRITER
from cheeseless.suite import run_suite
from tests.e2e.world import ACTOR
from tests.isolation.kit import SPY, Boxes, _below, _find
from tests.isolation.reports import BUILD, KINDS, PROGRAM, TESTS, Reports

OURS = Path(cheeseless.__file__).parent
PYTHON = Path(sys.executable).resolve()
LIBRARY = Path(pytest.__file__).parents[1]
# What a machine may have of these is there, by the real file behind it, and nothing else of /etc.
ETC = (
    *("alternatives", "ld.so.cache", "localtime", "nsswitch.conf", "ca-certificates"),
    *("ssl/certs", "ssl/cert.pem", "ssl/openssl.cnf"),
    *("pki/ca-trust", "pki/tls/certs", "pki/tls/cert.pem", "pki/tls/openssl.cnf"),
)
SYSTEM = [f"/{name}" for name in ("bin", "sbin", "lib", "lib32", "lib64")]
NODES = {"null": "1:3", "zero": "1:5", "full": "1:7", "random": "1:8", "urandom": "1:9"}
NODES |= {"tty": "5:0"}
# bubblewrap covers those that the user could write to, which happens only to root.
COVERED = {f"/proc/{name}" for name in ("sys", "sysrq-trigger", "irq", "bus")}
TRIAL = [OURS / name for name in ("contract.py", "results.py")]
TRIAL += [OURS / "inside" / f"{name}.py" for name in ("tests", "trial", "command", "candidate")]
UNSHARED = ("cgroup", "ipc", "mnt", "net", "pid", "user", "uts")
NOTHING = "0" * 16


def everywhere() -> dict[str, tuple[str, str]]:
    """Mounts of every box: where, how, and a kind of file system or the path that is shown."""
    found = {"/": ("rw", "tmpfs"), "/tmp": ("rw", "tmpfs"), "/dev": ("rw", "tmpfs")}
    found |= {"/proc": ("ro", "proc"), "/dev/pts": ("rw", "devpts"), "/usr": ("ro", "/usr")}
    found |= {f"/dev/{name}": ("rw", f"/dev/{name}") for name in NODES}
    if os.path.exists("/proc/keys"):  # covered, or it would name the keys of the operator
        found["/proc/keys"] = ("ro", "/dev/null")
    tops = [top for top in SYSTEM if os.path.isdir(top) and not os.path.islink(top)]
    files = [f"/etc/{name}" for name in ETC if os.path.exists(f"/etc/{name}")]
    return found | {path: ("ro", os.path.realpath(path)) for path in (*tops, *files)}


def as_here(*paths: Path) -> dict[str, tuple[str, str]]:
    """Read-only, and in the same place as on this machine."""
    return {str(path): ("ro", str(path)) for path in paths if not path.is_relative_to("/usr")}


def packages() -> list[Path]:
    """pytest, PyYAML and what they need, as the test writer has them for its trials."""
    found = set()
    for name in ("pytest", "pyyaml", "iniconfig", "packaging", "pluggy", "pygments", "colorama"):
        try:
            files = distribution(name).files or ()
        except PackageNotFoundError:
            continue
        found |= {file.parts[0] for file in files} - {"..", "__pycache__"}
    return [LIBRARY / name for name in sorted(found) if (LIBRARY / name).exists()]


def expected(reports: Reports, kind: str) -> dict[str, tuple[str, str]]:
    task = f"*/{reports.arena.task.root.parent.name}/{reports.arena.task.name}"
    python = as_here(PYTHON.parent, PYTHON.parents[1] / "lib")
    if kind == BUILD:
        return everywhere() | {"/work": ("rw", f"{task}/tmp/*/code")}
    if kind == PROGRAM:  # an overlay, or else a copy
        return everywhere() | {"/work": ("rw", f"overlay|{task}/tmp/*/.copy-*/files")}
    if kind == TESTS:
        ours = {"/tests": ("ro", f"{task}/tmp/*/tests"), "/cheeseless": ("ro", f"{OURS}/inside")}
        return everywhere() | python | as_here(LIBRARY) | ours
    own = {
        "/outbox": ("rw", f"{task}/outbox/{kind}"),
        "/home/agent": ("rw", f"{task}/home/{kind}"),
        "/home/agent/.login/key.txt": ("rw", f"{task}/turns/*-{kind}/login-0"),
        "/cheeseless/online.py": ("ro", f"{OURS}/inside/online.py"),
        **as_here(ACTOR, reports.arena.scenes / kind),  # the scripted agent itself
    }
    if kind == WRITER:
        own |= {"/work": ("ro", f"{task}/work/{kind}")}
        own |= {"/work/acceptance": ("rw", f"{task}/acceptance")}
        own |= {"/cheeseless/try-tests": ("ro", f"{task}/try-tests")}
        own |= as_here(*TRIAL, *packages())
    else:
        own |= {"/work": ("rw", f"{task}/work/{kind}")}
        own |= {"/work/acceptance/contract": ("ro", f"{task}/contract/{kind}")}
    return everywhere() | python | own


def is_from(found: dict[str, str], wanted: str) -> bool:
    """Paths are compared by their ends: what the kernel shows begins where a disk is mounted."""
    for one in wanted.split("|"):
        if "/" not in one:
            if found["type"] == one:
                return True
        elif fnmatch(found["root"], one) or fnmatch(one, f"*{found['root']}"):
            return found["root"] != "/"
    return False


def all_boxes(reports: Reports) -> list[tuple[str, dict[str, Any]]]:
    return [(kind, report["box"]) for kind in KINDS for report in reports.of[kind]]


def test_every_kind_of_box_reported(reports: Reports) -> None:
    """Both programs, two turns of a test writer and of a coder, and programs in between."""
    counts = {kind: len(reports.of[kind]) for kind in KINDS}
    assert all(counts.values()) and counts[WRITER] == counts[CODER] == 2, counts
    assert all(len(reports.program_of(role)) > 2 for role in (REFERENCE, CODER))
    began = [report["label"].split("-")[-1] for report in reports.of[CODER]]
    assert any(began[0] < r["label"].split("-")[-1] < began[1] for r in reports.program_of(CODER))


def check_mounts(kind: str, found: dict[str, Any], wanted: dict[str, tuple[str, str]]) -> None:
    extra = {t: m for t, m in found.items() if t not in wanted and t not in COVERED}
    assert not extra, f"new in the box of the {kind}: {extra}"
    assert not wanted.keys() - found.keys(), kind
    for target in found:
        access, source = wanted.get(target, ("ro", "proc"))
        right = found[target]["access"] == access and is_from(found[target], source)
        assert right, f"{kind}: {target} is {found[target]}, not {access} {source}"


def test_mounts(reports: Reports) -> None:
    for kind, box in all_boxes(reports):
        check_mounts(kind, box["mounts"], expected(reports, kind))


def test_the_top_of_the_file_system(reports: Reports) -> None:
    system = {"dev", "etc", "home", "proc", "tmp", "usr"}
    system |= {Path(top).name for top in SYSTEM if os.path.exists(top)}
    for kind, box in all_boxes(reports):
        mounted = {target.split("/")[1] for target in expected(reports, kind)} - {""}
        assert set(box["top"]) == system | mounted, kind


def test_environments(reports: Reports) -> None:
    """Names and values. An agent has its own login, and nobody else has any."""
    plain = {"HOME": "/home/agent", "TMPDIR": "/tmp", "LANG": "C.UTF-8", "TERM": "dumb"}
    proxy = {f"{name}_PROXY": "http://127.0.0.1:3128" for name in ("HTTP", "HTTPS", "ALL")}
    proxy["NO_PROXY"] = "localhost,127.0.0.1,::1"
    proxy |= {name.lower(): value for name, value in proxy.items()}
    for kind, box in all_boxes(reports):
        wanted = {**plain, "PATH": "/usr/local/bin:/usr/bin:/bin"}
        wanted["PWD"] = "/tests" if kind == TESTS else "/work"
        if kind in AGENTS:
            login = {f"KEY_OF_{kind.upper().replace('-', '_')}": reports.keys[kind]}
            wanted |= proxy | login
        if kind == TESTS:
            wanted |= {"PYTHONPATH": str(LIBRARY), "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}
        assert box["environment"] == wanted, kind


def test_no_login_is_left_anywhere(reports: Reports) -> None:
    """Except in the reports: each agent was asked to write down its whole environment."""
    places = [(p, d) for p, d in _below(reports.arena.task.root) if "/spy/" not in p]
    assert _find(reports.keys, places) == set()
    own = reports.arena.task.root / "home" / CODER / ".login" / "key.txt"
    assert own.read_text() == ""  # where it was mounted


def test_processes_and_what_they_have_open(reports: Reports) -> None:
    """bubblewrap's first process holds no pipe that tells the host how the box ended. Agents get
    the door to the network only through ``online.py``, and the tests have one line to the host."""
    pipes = ["pipe:[N]"] * 3
    for kind, box in all_boxes(reports):
        first, *others = [box["processes"][pid] for pid in sorted(box["processes"], key=int)]
        plain = pipes
        if kind in AGENTS:
            printed = [name for name in first["open"] if name.endswith("/stderr.txt")]
            assert len(printed) == 1 and fnmatch(printed[0], f"*/turns/*-{kind}/stderr.txt")
            plain = sorted([*printed, *pipes[1:]])
        assert first["open"] == sorted([*plain, "anon_inode:[eventfd]"]), kind
        assert first["environment"] == [] and "bwrap" in first["command"].split()[0]
        commands = [re.sub(r"^\S*/", "", process["command"]) for process in others]
        if kind in AGENTS:
            way_out, agent = others
            assert "/cheeseless/online.py" in commands[0] and str(ACTOR) in commands[1]
            # It has the line to the host open, and lets nobody in the box see or take that: the
            # links are refused, and to an ordinary user even the list of them.
            assert way_out["open"] in ([], ["unreadable"]) and way_out["environment"] == []
            # The spy calls the kernel through libffi, which may keep a file of its own open.
            assert [name for name in agent["open"] if "/libffi.so" not in name] == plain
        elif kind == TESTS:
            assert len(others) == 1 and "/cheeseless/tests.py" in commands[0]
            # pytest puts files of its own in the place of what the tests print.
            links = [n for n in others[0]["open"] if not n.startswith(("pipe:", "/tmp/", "/dev/"))]
            assert links == ["socket:[N]"]
        else:
            assert len(others) == 1 and others[0]["open"] == pipes, kind


def test_no_privileges(reports: Reports) -> None:
    for kind, box in all_boxes(reports):
        status = box["status"]
        assert status.pop("Uid") == status.pop("Gid") == "1000 1000 1000 1000", kind
        assert status.pop("NoNewPrivs") == "1" and status.pop("Seccomp") == "2", kind
        # Only root can leave the other groups of its user. In a box they are nobody's.
        assert set(status.pop("Groups").split()) <= {"1000", "65534"}, kind
        assert set(status.values()) == {NOTHING}, kind
        assert [m[0] + m[2] for m in box["maps"]] == ["10001", "10001"], kind  # one user, one group


def test_network(reports: Reports) -> None:
    """Agents have the proxy that ``online.py`` offers. Nobody else has anything to connect to."""
    for kind, box in all_boxes(reports):
        network = box["network"]
        assert set(network.pop("families")) <= {1, 2, 10, 16}, kind  # unix, IPv4, IPv6, netlink
        proxy = ["tcp 0100007F:0C38"] if kind in AGENTS else []
        wanted = {"interfaces": ["lo"], "routes": 0, "listening": proxy, "named sockets": []}
        assert network == wanted, kind


def test_devices(reports: Reports) -> None:
    links = {"core": "/proc/kcore", "fd": "/proc/self/fd", "ptmx": "pts/ptmx"}
    links |= {name: f"/proc/self/fd/{n}" for n, name in enumerate(("stdin", "stdout", "stderr"))}
    wanted = {name: f"device {number}" for name, number in NODES.items()}
    wanted |= {name: f"link to {target}" for name, target in links.items()}
    for kind, box in all_boxes(reports):
        assert box["devices"] == {**wanted, "pts": "dir", "shm": "dir"}, kind


def test_namespaces(reports: Reports) -> None:
    """Nobody shares one with this machine, and the tests share none with the program they run."""
    here = {name: os.readlink(f"/proc/self/ns/{name}") for name in UNSHARED}
    for kind, box in all_boxes(reports):
        assert not {n for n in UNSHARED if box["namespaces"][n] == here[n]}, kind
    # Program boxes ran while the box of their tests did. The label says when a report was made.
    tests, programs = reports.of[TESTS], reports.of[PROGRAM]
    for program in programs:
        when = int(program["label"].split("-")[-1])
        around = [t for t in tests if int(t["label"].split("-")[-1]) < when][-1]
        for name in UNSHARED:
            assert program["box"]["namespaces"][name] != around["box"]["namespaces"][name]


def test_the_two_coders_have_the_same_box(reports: Reports) -> None:
    """Apart from their names, in the places that are their own."""

    def view(role: str) -> dict[str, Any]:
        box = {k: v for k, v in reports.of[role][0]["box"].items() if k != "namespaces"}
        text = repr(box).replace(reports.keys[role], "KEY").replace(role, "ROLE")
        text = text.replace(role.upper(), "ROLE")
        return {"box": re.sub(r"turns/\d+-", "turns/N-", text)}

    assert view(REFERENCE) == view(CODER)


def test_the_box_of_tests_in_another_language(tmp_path: Path, boxes: Boxes) -> None:
    """The contract's own command gets the operator's tools, and nothing of pytest."""
    tool = tmp_path / "tool"
    for folder in (tool, tmp_path / "tests" / "hidden", tmp_path / "project"):
        folder.mkdir(parents=True)
    look = f"""{SPY}
import subprocess
subprocess.run(["candidate"], input=json.dumps(box()).encode(), check=True)
print("1..1")
print("ok 1 - it: works")
"""
    (tmp_path / "tests" / "hidden" / "look.py").write_text(look)
    command = ("python3", "hidden/look.py")
    contract = Contract("t", "s", (Criterion("it", "works"),), ("/bin/cat",), tests=command)
    settings = SandboxConfig((str(tool),), (str(tool),), {"TOOL": "yes"})
    places = (tmp_path / "tests", tmp_path / "project")
    report = run_suite(contract, *places, settings, timeout=60, call_timeout=30)
    assert [test.outcome for test in report.tests] == ["passed"], report
    [found] = [json.loads(start.stdin) for start in boxes.started if start.stdin]
    ours = {"/tests": ("ro", str(tmp_path / "tests")), "/cheeseless": ("ro", f"{OURS}/inside")}
    python = as_here(PYTHON.parent, PYTHON.parents[1] / "lib")
    check_mounts("test command", found["mounts"], everywhere() | python | as_here(tool) | ours)
    plain = {"HOME", "LANG", "PATH", "PWD", "TERM", "TMPDIR", "TOOL"}
    bwrap, runner, tests = (found["processes"][pid] for pid in sorted(found["processes"], key=int))
    assert bwrap["open"] == sorted([*["pipe:[N]"] * 3, "anon_inode:[eventfd]"])
    assert "/cheeseless/command.py" in runner["command"] and set(runner["environment"]) == plain
    assert "hidden/look.py" in tests["command"]
    assert set(tests["environment"]) == plain | {"RESULTS"}
    assert tests["open"] == ["/dev/null", "pipe:[N]", "pipe:[N]"]  # and no line to the host
    assert found["network"]["listening"] == [] and found["network"]["interfaces"] == ["lo"]
