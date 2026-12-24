"""What every box has of a network, to the last interface, and who can be reached from it.

One task with everything in it: three agents with a list of hosts each, a build that may download
something, the program, and the tests. All of them look around. The internet is the proxy of this
machine, played by the test: whatever leaves a box by any allowed way arrives there.
"""

from __future__ import annotations

import base64
import json
import socket
import threading
from collections.abc import Iterator
from contextlib import suppress
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import pytest

from cheeseless import hello, suite
from cheeseless.config import SandboxConfig
from cheeseless.contract import parse
from cheeseless.egress import open_egress
from cheeseless.sandbox import Box, interpreter, run
from cheeseless.state import AGENTS, CODER, REFERENCE, WRITER
from tests.e2e.world import CRITERIA, GOOD, SPEC
from tests.isolation.kit import SPY, Arena, Boxes, audit, guard, scene_spy, writes

BUILD = "build"
PLACES = (*AGENTS, BUILD)  # what may go online, each to a host of its own
HOSTS = {place: f"{place}.example" for place in PLACES}
PROXY = "tcp 0100007F:0C38"  # 127.0.0.1:3128
ONLINE = {f"{name}_PROXY" for name in ("HTTP", "HTTPS", "ALL", "NO")}
ONLINE |= {name.lower() for name in ONLINE}
ALWAYS = {"HOME", "LANG", "PATH", "PWD", "TERM", "TMPDIR"}


@dataclass
class Internet:
    """The proxy of this machine. Remembers who was asked for, and whom the client then greeted."""

    server: socket.socket
    heard: list[tuple[str, str]] = field(default_factory=list)
    strangers: list[bytes] = field(default_factory=list)  # who came without the password

    PASSWORD = "olgas-proxy-password"

    @property
    def port(self) -> int:
        return int(self.server.getsockname()[1])

    def serve(self) -> None:
        with suppress(OSError):
            while True:
                link, _address = self.server.accept()
                threading.Thread(target=self._answer, args=(link,), daemon=True).start()

    def _answer(self, link: socket.socket) -> None:
        with link, suppress(OSError):
            head = b""
            while not head.endswith(b"\r\n\r\n") and (byte := link.recv(1)):
                head += byte
            login = base64.b64encode(f"olga:{self.PASSWORD}".encode())
            if b"Proxy-Authorization: Basic " + login not in head:
                self.strangers.append(head)
                return
            target = head.split(b" ")[1].decode()
            link.sendall(b"HTTP/1.1 200 OK\r\n\r\n")
            try:
                name = str(hello.server_name(hello.read(link.recv)))
            except hello.NotAllowed as exc:
                name = f"nobody {exc}".strip()
            self.heard.append((target, name))
            link.sendall(f"I am {target}".encode())


def questions(own: str, port: int) -> list[tuple[Any, ...]]:
    """What each box asks the proxy for, and what should come of it is in :func:`answers`."""
    http = b"GET / HTTP/1.1\r\nHost: %s\r\n\r\n" % own.encode()
    return [
        *((f"{host}:443",) for host in HOSTS.values()),
        *((f"{own}:22",), (f"{own}:80",)),
        *((f"127.0.0.1:{port}",), (f"localhost:{port}",)),
        (f"{own}:443", b"another"),
        (f"{own}:443", http),
    ]


def answers(place: str) -> list[str]:
    served = [f"I am {host}:443" if at == place else "403" for at, host in HOSTS.items()]
    return [*served, *["403"] * 4, *["access denied"] * 2]


def look(place: str, port: int) -> str:
    """The call of the spy that asks all of it. One greeting is for the host of somebody else."""
    asked = repr(questions(HOSTS[place], port)).replace("b'another'", "greeting('evil.example')")
    return f"connections({port}, {asked})"


@dataclass
class Seen:
    """What the boxes of the task saw."""

    arena: Arena
    internet: Internet
    boxes: Boxes
    reports: dict[str, dict[str, Any]]


@pytest.fixture(scope="module")
def seen(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Seen]:
    with (
        pytest.MonkeyPatch.context() as patch,
        socket.create_server(("127.0.0.1", 0), backlog=64) as server,
        socket.socket(socket.AF_UNIX) as named,
    ):
        internet = Internet(server)
        port = internet.port
        named.bind(f"\0cheeseless-{port}")
        named.listen()
        threading.Thread(target=internet.serve, daemon=True).start()
        arena = Arena(tmp_path_factory.mktemp("network"), patch)
        patch.setenv("HTTPS_PROXY", f"http://olga:{internet.PASSWORD}@127.0.0.1:{port}")
        patch.delenv("https_proxy", raising=False)
        arena.contract(criteria=f"{CRITERIA}build: [[python3, build.py]]\n")
        plain = arena.config()
        agents = {r: replace(a, hosts=(HOSTS[r],)) for r, a in plain.roles.items()}
        config = replace(
            plain,
            roles=agents,
            agents={agent.name: agent for agent in agents.values()},
            sandbox=SandboxConfig(build_hosts=(HOSTS[BUILD],)),
        )
        patch.setattr(arena, "config", lambda: config)
        boxes = Boxes.watch(patch)

        # A build also tries to use up what the host has: afterwards there is still a verdict.
        flood = """
links = [socket.socket() for _ in range(700)]
for link in links:
    link.setblocking(False)
    link.connect_ex(("127.0.0.1", 3128))
"""
        build = f"{SPY}\nprint(json.dumps({look(BUILD, port)}))\n{flood}"
        program = f"""{SPY}
if "--look" in sys.argv:
    sys.exit(print(json.dumps(connections({port}, [("{HOSTS[CODER]}:443",)]))))
if "--reach" in sys.argv:
    sys.exit(print(json.dumps(reach(int(sys.argv[-1])))))
if "--note" in sys.argv:
    sys.exit(print("noted"))
{GOOD}"""
        # The tests look around as well. What they saw they give to the program as its input: that
        # is the way out of their box. They also open a door that the program could come through.
        looks = f"""{SPY}
import pytest

@pytest.mark.criterion("join")
def test_looks(candidate):
    with socket.create_server(("127.0.0.1", 0)) as server, socket.socket(socket.AF_UNIX) as named:
        port = server.getsockname()[1]
        named.bind(f"\\0cheeseless-{{port}}")
        named.listen()
        mine, theirs = reach(port), candidate.run(["--reach", str(port)]).stdout
    assert candidate.run(["--look"]).returncode == 0
    report = connections({port}, [("{HOSTS[CODER]}:443",)])
    report |= {{"their own server": mine, "the program at their server": json.loads(theirs)}}
    assert candidate.run(["--note"], stdin=json.dumps(report)).stdout == "noted\\n"
"""
        arena.play(
            WRITER,
            arena.hide(writes("acceptance/hidden/test_looks.py", looks))
            + scene_spy(look(WRITER, port)),
        )
        for role in (REFERENCE, CODER):
            files = arena.program(role, program) + writes("build.py", build)
            arena.play(role, files + scene_spy(look(role, port)))
        arena.finish()
        reports = {role: arena.reports(role)[0]["connections"] for role in AGENTS}
        for started in (s for s in boxes.started if s.done.code == 0):
            if "build.py" in started.command:
                reports[BUILD] = json.loads(started.done.out)
            if {"slug.py", "--look"} <= {*started.command}:
                reports["program"] = json.loads(started.done.out)
            if {"slug.py", "--note"} <= {*started.command}:
                reports["tests"] = json.loads(started.stdin)
        yield Seen(arena, internet, boxes, reports)
        audit(arena.task)
        guard(arena)
        server.shutdown(socket.SHUT_RDWR)


BOXES = (*PLACES, "program", "tests")


@pytest.mark.parametrize("place", BOXES)
def test_what_a_box_has_of_a_network(seen: Seen, place: str) -> None:
    """One interface, which leads back to the box. Agents and builds find the proxy there."""
    found, online = seen.reports[place]["network"], place in PLACES
    families = found.pop("families")
    assert found == {
        "interfaces": ["lo"],
        "routes": 0,
        "listening": [PROXY] if online else [],
        "named sockets": [],
    }
    sixth = {socket.AF_INET6} if Path("/proc/net/if_inet6").exists() else set()
    assert set(families) == {socket.AF_UNIX, socket.AF_INET, socket.AF_NETLINK, *sixth}


@pytest.mark.parametrize("place", BOXES)
def test_nobody_is_reached_without_the_proxy(seen: Seen, place: str) -> None:
    assert not any(seen.reports[place]["reach"].values()), seen.reports[place]["reach"]


def test_the_program_does_not_reach_the_box_of_the_tests(seen: Seen) -> None:
    """Both are there at the same time, and the tests keep a server open for it."""
    report = seen.reports["tests"]
    own = report["their own server"]
    assert own["the loopback of the host"] and own["a named socket of the host"]  # it does listen
    assert not any(report["the program at their server"].values())


@pytest.mark.parametrize("place", BOXES)
def test_the_proxy_knows_a_list_for_each_box(seen: Seen, place: str) -> None:
    """The host on it, on its port, under its name: everything else is refused."""
    expected = answers(place) if place in PLACES else ["ConnectionRefusedError"]
    assert seen.reports[place]["answers"] == expected


def test_nothing_else_left_this_machine(seen: Seen) -> None:
    """The requests that asked a listed host for something else ended before it heard of them."""
    heard = {(f"{h}:443", name) for h in HOSTS.values() for name in (h, "nobody")}
    assert set(seen.internet.heard) == heard and seen.internet.strangers == []


@pytest.mark.parametrize("place", BOXES)
def test_what_a_box_inherits(seen: Seen, place: str) -> None:
    """Pipes, a file for stderr, and the variables of the proxy. Only the tests have a line to the
    host; the one of the proxy belongs to online.py, which nobody in the box can look into."""
    report, online = seen.reports[place], place in PLACES
    own = {"PYTHONPATH", "PYTEST_DISABLE_PLUGIN_AUTOLOAD", "PYTEST_VERSION", "PYTEST_CURRENT_TEST"}
    expected = ALWAYS | (ONLINE if online else set()) | (own if place == "tests" else set())
    assert set(report["environment"]) - {"LC_CTYPE"} == expected
    sockets = 0
    for process in report["processes"].values():
        if "/cheeseless/online.py" in process["command"] and "bwrap" not in process["command"]:
            assert process["open"] in ([], ["unreadable"]) and process["environment"] == []
        else:
            sockets += sum(name.startswith("socket:") for name in process["open"])
    assert sockets == (1 if place == "tests" else 0)
    assert Internet.PASSWORD not in json.dumps(report)


def test_only_builds_get_a_way_out_from_the_host(seen: Seen) -> None:
    """Of all the boxes that it starts itself, for whatever reason."""
    online = [started for started in seen.boxes.started if started.box.fds]
    assert len(online) >= 3 and all("build.py" in started.command for started in online)
    assert any("slug.py" in started.command for started in seen.boxes.started)


def test_a_build_without_a_list_is_offline(tmp_path: Path) -> None:
    looks = "print(json.dumps([network()['listening'], dial('a.example:443'), *os.environ]))"
    (tmp_path / "build.py").write_text(f"{SPY}\n{looks}\nsys.exit(1)\n")
    contract = parse(f"{CRITERIA}build: [[python3, build.py]]\n", SPEC)
    built = suite.build(contract, tmp_path, SandboxConfig(), timeout=60)
    listening, answer, *names = json.loads(built.log.splitlines()[1])
    assert (listening, answer) == ([], "ConnectionRefusedError")
    assert "HOME" in names and not ONLINE & set(names)


# -- boxes of different tasks --------------------------------------------------------------------

WAITS = f"""{SPY}
import threading, time
server = socket.create_server(("0.0.0.0", PORT))
named = socket.socket(socket.AF_UNIX)
named.bind(f"\\0cheeseless-{{PORT}}")
named.listen()
open("/dev/shm/meeting", "w").close()
open("/tmp/meeting", "w").close()
print(json.dumps(reach(PORT)), flush=True)
time.sleep(4)
"""
COMES = f"""{SPY}
import time
time.sleep(2)
found = {{**reach(PORT), "a file": os.path.exists("/tmp/meeting")}}
found["shared memory"] = os.path.exists("/dev/shm/meeting")
for host in ("127.0.0.1", "0.0.0.0", "box", "localhost", "[::1]"):
    found[f"by the proxy to {{host}}"] = dial(f"{{host}}:{{PORT}}") != "403"
print(json.dumps(found))
"""


def test_two_agents_at_work_cannot_meet() -> None:
    """Two tasks may run at once, and both have a proxy that listens on the same port."""
    found: dict[str, dict[str, bool]] = {}

    def start(name: str, script: str) -> None:
        with open_egress([f"{name}.example"]) as way_out:
            command = [interpreter()[0], "-I", "-c", script.replace("PORT", "40404")]
            done = run(way_out.attach(Box(cwd="/")), way_out.wrap(command), timeout=60)
            found[name] = json.loads(done.out or b"{}")

    scripts = {"one": WAITS, "two": COMES}
    threads = [threading.Thread(target=start, args=item) for item in scripts.items()]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert found["one"]["the loopback of the host"]  # the first one does wait there
    assert len(found["two"]) == 12 and not any(found["two"].values()), found["two"]


def test_the_proxys_socket_is_out_of_reach() -> None:
    """It was made on the host. Whoever holds it can list the host's network interfaces, and leave a
    name in the host's network for another box to find."""
    script = """
import ctypes, os
libc, parent = ctypes.CDLL(None, use_errno=True), os.getppid()
words = open(f"/proc/{parent}/cmdline").read().split("\\0")
fd = int(words[words.index("/cheeseless/online.py") + 1])
got = libc.syscall(438, os.pidfd_open(parent), fd, 0)  # pidfd_getfd
print("taken" if got >= 0 else os.strerror(ctypes.get_errno()))
try: print(len(open(f"/proc/{parent}/environ").read()))
except OSError as exc: print(exc.strerror)
"""
    with open_egress([]) as way_out:
        command = [interpreter()[0], "-I", "-c", script]
        done = run(way_out.attach(Box(cwd="/")), way_out.wrap(command), timeout=20)
    assert done.out == b"Operation not permitted\nPermission denied\n", done
