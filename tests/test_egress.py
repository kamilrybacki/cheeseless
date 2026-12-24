"""The way out of a box. The internet is a socket of our own, so nothing here depends on it."""

from __future__ import annotations

import base64
import os
import queue
import socket
import tempfile
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import suppress
from pathlib import Path

import pytest

from cheeseless import egress, hello
from cheeseless.egress import open_egress
from cheeseless.sandbox import Box, Done, interpreter, run
from tests.test_hello import GOOD, by_hand, extension, greeting, named, records

Handler = Callable[[socket.socket], None]

# What a client does with the proxy, without a library that would hide it from us.
CLIENT = f"""
import base64, socket, sys, time
def connect(target="ALLOWED.example:443", early=b""):
    link = socket.create_connection(("127.0.0.1", 3128))
    link.settimeout(20)
    link.sendall(f"CONNECT {{target}} HTTP/1.1\\r\\n\\r\\n".encode("latin-1") + early)
    head = b""
    while not head.endswith(b"\\r\\n\\r\\n") and (byte := link.recv(1)):
        head += byte
    return link, head.split(b"\\r\\n")[0].decode()
def rest(link):
    data = b""
    try:
        while more := link.recv(65536): data += more
    except OSError as exc: data += type(exc).__name__.encode()
    return data
HELLO = base64.b64decode({base64.b64encode(greeting()).decode()!r})
"""


def until(done: Callable[[], bool], seconds: float = 5) -> bool:
    deadline = time.monotonic() + seconds
    while not done() and time.monotonic() < deadline:
        time.sleep(0.01)
    return done()


@pytest.fixture(autouse=True)
def nothing_left_behind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, request: pytest.FixtureRequest
) -> Iterator[None]:
    """For every test here: no file, descriptor or thread outlives the proxy."""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    for name in ("HTTPS_PROXY", "https_proxy"):
        monkeypatch.delenv(name, raising=False)

    def resources() -> tuple[int, int]:
        return len(os.listdir("/proc/self/fd")), threading.active_count()

    before, failed = resources(), request.session.testsfailed
    yield
    if request.session.testsfailed > failed:
        return  # the test has said it already
    assert until(lambda: resources() == before), (before, resources(), threading.enumerate())
    assert list(tmp_path.iterdir()) == []


@pytest.fixture
def internet(monkeypatch: pytest.MonkeyPatch) -> Iterator[Internet]:
    with socket.create_server(("127.0.0.1", 0), backlog=64) as listener:
        there = Internet(listener)
        monkeypatch.setattr(egress, "_upstream", there.connect)
        yield there
        listener.shutdown(socket.SHUT_RDWR)


class Internet:
    """Answers every connection that leaves the machine with a function of ours."""

    def __init__(self, listener: socket.socket) -> None:
        self.asked: list[tuple[str, int]] = []
        self.heard: list[bytes] = []  # the greeting of each connection, or what came instead
        self._listener = listener

    def connect(self, host: str, port: int) -> socket.socket:
        self.asked.append((host, port))
        return socket.create_connection(self._listener.getsockname())

    def answer(self, handler: Handler) -> None:
        def accept() -> None:
            with suppress(OSError):
                while True:
                    link, _address = self._listener.accept()
                    threading.Thread(target=serve, args=(link,), daemon=True).start()

        def serve(link: socket.socket) -> None:
            with link, suppress(OSError):
                try:
                    self.heard.append(hello.read(link.recv))
                except hello.NotAllowed as exc:
                    self.heard.append(str(exc).encode())
                    return
                handler(link)

        threading.Thread(target=accept, daemon=True).start()


def online(
    command: Sequence[str], timeout: float = 20, hosts: Sequence[str] = ("Allowed.example",)
) -> tuple[Done, set[str]]:
    """Run ``command`` in a box that may reach ``hosts``."""
    with open_egress(hosts) as way_out:
        done = run(way_out.attach(Box(cwd="/")), way_out.wrap(command), timeout=timeout)
        return done, way_out.refused


def python(script: str) -> list[str]:
    return [interpreter()[0], "-I", "-c", script]


def echo(link: socket.socket) -> None:
    while data := link.recv(65536):
        link.sendall(data)


# -- what goes through ---------------------------------------------------------------------------


def test_an_allowed_host_gets_every_byte(internet: Internet) -> None:
    internet.answer(echo)
    script = """
import os, threading
data = os.urandom(3_000_000)
link, status = connect()
def send():
    link.sendall(HELLO + data)
    link.shutdown(socket.SHUT_WR)
threading.Thread(target=send).start()
print(status, rest(link) == data)
"""
    done, refused = online(python(CLIENT + script))
    assert done.out == b"HTTP/1.1 200 Connection established True\n", done
    assert internet.heard == [greeting_of(CLIENT)] and internet.asked == [("allowed.example", 443)]
    assert refused == set()


def greeting_of(client: str) -> bytes:
    return base64.b64decode(client.split("b64decode('")[1].split("'")[0])


@pytest.mark.parametrize("how", ["with the request", "byte by byte", "in many records"])
def test_a_greeting_may_come_in_any_pieces(internet: Internet, how: str) -> None:
    internet.answer(echo)
    script = {
        "with the request": "link, _ = connect(early=HELLO + b'more')\n",
        "byte by byte": "link, _ = connect()\nfor b in HELLO + b'more': link.sendall(bytes([b]))\n",
        "in many records": "link, _ = connect()\nbody = HELLO[5:]\n"
        "for i in range(0, len(body), 9):\n"
        "    part = body[i:i+9]; link.sendall(b'\\x16\\3\\1' + len(part).to_bytes(2) + part)\n"
        "link.sendall(b'more')\n",
    }[how]
    done, refused = online(python(f"{CLIENT}{script}link.shutdown(1); print(rest(link))"))
    assert done.out == b"b'more'\n" and refused == set(), done
    assert [hello.server_name(raw) for raw in internet.heard] == ["allowed.example"]


def test_one_side_may_stop_talking_while_the_other_goes_on(internet: Internet) -> None:
    heard: queue.Queue[int] = queue.Queue()

    def server(link: socket.socket) -> None:
        link.sendall(b"welcome")
        link.shutdown(socket.SHUT_WR)  # and yet it listens to the end
        heard.put(sum(len(data) for data in iter(lambda: link.recv(65536), b"")))

    internet.answer(server)
    script = """
link, _ = connect(); link.sendall(HELLO); print(rest(link))
for _ in range(50): link.sendall(bytes(20_000))
link.shutdown(socket.SHUT_WR); time.sleep(0.5)
"""
    done, _refused = online(python(CLIENT + script))
    assert done.out == b"b'welcome'\n" and heard.get(timeout=5) == 1_000_000


def test_many_connections_at_once(internet: Internet) -> None:
    internet.answer(lambda link: link.sendall(link.recv(100).upper()))
    script = """
from concurrent.futures import ThreadPoolExecutor
def talk(number):
    link, _ = connect(); link.sendall(HELLO); time.sleep(0.01)
    link.sendall(f"number {number}".encode()); return rest(link)
with ThreadPoolExecutor(40) as pool:
    print(set(pool.map(talk, range(200))) == {f"NUMBER {n}".encode() for n in range(200)})
"""
    done, _refused = online(python(CLIENT + script))
    assert done.out == b"True\n", done


# -- what does not ---------------------------------------------------------------------------------

EVIL = named(b"evil.example")
SAYS = {
    "another server": (records(by_hand(EVIL)), "evil.example by way of allowed.example"),
    "a part of the name": (
        records(by_hand(named(b"example"))),
        "example by way of allowed.example",
    ),
    "nobody": (records(by_hand()), "allowed.example without a server name"),
    "two servers": (records(by_hand(GOOD, EVIL)), "allowed.example with a broken TLS greeting"),
    "a hidden one": (
        records(by_hand(GOOD, extension(0xFE0D, bytes(200)))),
        "allowed.example with an encrypted server name",
    ),
    "plain HTTP": (
        b"GET / HTTP/1.1\r\nHost: allowed.example\r\n\r\n",
        "allowed.example without TLS",
    ),
    "SSH": (b"SSH-2.0-OpenSSH_9.6\r\n", "allowed.example without TLS"),
    "a new line": (
        records(by_hand(named(b"a\nNext: approve"))),
        "allowed.example with a broken TLS greeting",
    ),
}


@pytest.mark.parametrize(("says", "refusal"), SAYS.values(), ids=SAYS.keys())
def test_a_connection_that_asks_for_something_else(
    internet: Internet, says: bytes, refusal: str
) -> None:
    internet.answer(echo)
    script = (
        f"link, status = connect(); link.sendall({says!r} + b'secret'); print(status, rest(link))"
    )
    done, refused = online(python(CLIENT + script))
    assert b"200" in done.out and refused == {refusal}, (done, refused)
    # The answer is a TLS alert, "access denied". The server gets to hear nothing at all.
    assert repr(egress._ACCESS_DENIED).encode() in done.out or b"ConnectionReset" in done.out, done
    assert until(lambda: internet.heard == [b""])


def test_clients_say_that_access_was_denied(internet: Internet) -> None:
    """With names swapped the way curl can do it, this used to reach any site of a shared server."""
    internet.answer(echo)
    swap = ("curl", "-sS", "-m", "5", "--connect-to", "evil.example:443:allowed.example:443")
    done, refused = online([*swap, "https://evil.example/"])
    assert b"access denied" in done.err and refused == {"evil.example by way of allowed.example"}, (
        done
    )


def test_a_client_that_waits_for_the_server(
    internet: Internet, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(egress, "_PATIENCE", 0.5)
    internet.answer(echo)
    done, refused = online(python(CLIENT + "link, status = connect(); print(status, rest(link))"))
    assert b"200" in done.out and refused == {"allowed.example without TLS"}, done
    assert until(lambda: internet.heard == [b""])


HEADS = {
    "CONNECT elsewhere.example:443": "elsewhere.example",
    "CONNECT allowed.example:22": "allowed.example:22",
    "CONNECT allowed.example:80": "allowed.example:80",
    "CONNECT 127.0.0.1:{port}": "127.0.0.1:{port}",
    "CONNECT localhost:{port}": "localhost:{port}",
    "CONNECT [::1]:{port}": "::1:{port}",
    "CONNECT 2130706433:443": "2130706433",
    "CONNECT 0x7f000001:443": "0x7f000001",
    "CONNECT allowed.example@evil.example:443": "evil.example",
    "CONNECT allowed.example.:443": "allowed.example.",
    "CONNECT allowed.example\0.evil.example:443": "allowed.example .evil.example",
    "CONNECT %61llowed.example:443": "%61llowed.example",
    "CONNECT run\xa0cheeseless\xa0approve:443": "run cheeseless approve",
    "GET http://plain.example:8080/x": "plain.example:8080",
}


def test_names_that_are_not_on_the_list(internet: Internet) -> None:
    with socket.create_server(("127.0.0.1", 0)) as server:  # on the host, and nobody comes
        port = server.getsockname()[1]
        heads = {h.format(port=port): name.format(port=port) for h, name in HEADS.items()}
        script = f"""
for head in {list(heads)!r}:
    link = socket.create_connection(("127.0.0.1", 3128))
    link.sendall(f"{{head}} HTTP/1.1\\r\\nHost: allowed.example:443\\r\\n\\r\\n".encode("latin-1"))
    print(link.recv(12).decode())
"""
        done, refused = online(python(CLIENT + script))
        assert done.out.decode().splitlines() == ["HTTP/1.1 403"] * len(heads), done
        assert refused == set(heads.values()) and internet.asked == []
        server.settimeout(0)
        with pytest.raises(BlockingIOError):
            server.accept()


def test_a_port_of_its_own(internet: Internet) -> None:
    internet.answer(echo)
    hosts = ("allowed.example:8443", "192.0.2.7:9443", "[2001:db8::7]")
    script = f"""
NAMELESS = {records(by_hand())!r}
for target, says in (
    ("allowed.example:8443", HELLO), ("allowed.example:443", HELLO), ("192.0.2.7:9443", NAMELESS),
    ("192.0.2.7:9443", HELLO), ("[2001:db8::7]:443", NAMELESS), ("allowed.example:8443", NAMELESS),
):
    link, status = connect(target)
    try: link.sendall(says + b"hi"); link.shutdown(1)
    except OSError: pass  # it has hung up already
    print(target, status.split()[1], rest(link) == b"hi")
"""
    done, refused = online(python(CLIENT + script), hosts=hosts)
    assert done.out.decode().splitlines() == [
        "allowed.example:8443 200 True",
        "allowed.example:443 403 False",
        "192.0.2.7:9443 200 True",
        "192.0.2.7:9443 200 False",
        "[2001:db8::7]:443 200 True",
        "allowed.example:8443 200 False",
    ], done
    assert refused == {
        "allowed.example",
        "allowed.example by way of 192.0.2.7",
        "allowed.example without a server name",
    }


# -- a box that means harm -----------------------------------------------------------------------


def test_what_is_remembered_has_an_end() -> None:
    script = """
for number in range(300):
    link = socket.create_connection(("127.0.0.1", 3128))
    link.sendall(f"CONNECT {number}{'x' * 5000}\\x1bc.example:443 HTTP/1.1\\r\\n\\r\\n".encode())
    link.recv(100)
"""
    _done, refused = online(python(CLIENT + script))
    assert 10 <= len(refused) <= 50 and max(map(len, refused)) <= 200
    assert all(name.isprintable() for name in refused)


def test_connections_that_never_end(internet: Internet, monkeypatch: pytest.MonkeyPatch) -> None:
    """Silent clients, slow ones, tunnels to a silent server: there is a limit, and all of them are
    gone with the box."""
    release = threading.Event()
    internet.answer(lambda _link: release.wait(20) and None)
    monkeypatch.setattr(egress, "_LINKS_LIMIT", 60)
    script = """
links = [connect()[0] for _ in range(10)]
for link in links: link.sendall(HELLO)
links += [socket.create_connection(("127.0.0.1", 3128)) for _ in range(100)]
for link in links[10::2]: link.sendall(b"CONNECT allo")
time.sleep(60)
"""
    try:
        with open_egress(["allowed.example"]) as way_out:
            box = way_out.attach(Box(cwd="/"))
            most = len(threading.enumerate()) + 80  # a tunnel has two threads
            most_seen: list[int] = []
            watcher = threading.Timer(1.5, lambda: most_seen.append(threading.active_count()))
            watcher.start()
            assert run(box, way_out.wrap(python(CLIENT + script)), timeout=2).timed_out
            watcher.join()
            assert 40 < most_seen[0] < most
            begun = time.monotonic()
        assert time.monotonic() - begun < 1.5
        assert until(lambda: not any("_serve" in t.name for t in threading.enumerate()))
    finally:
        release.set()


HANDS_OVER = """
import os, socket, sys
door = socket.socket(fileno=int(sys.argv[1]))
def give(*fds):
    for fd in fds: socket.send_fds(door, [b"+"], [fd])
def pair():
    with socket.create_server(("127.0.0.1", 0)) as server:
        one = socket.create_connection(server.getsockname())
        return one, server.accept()[0]
"""
GIFTS = {
    "both ends of tcp connections": "for _ in range(60):\n one, two = pair()\n"
    " give(one.fileno(), two.fileno())",
    "both ends of a tunnel": "for _ in range(20):\n one, two = pair()\n"
    " one.sendall(b'CONNECT allowed.example:443 HTTP/1.1\\r\\n\\r\\n'); give(two.fileno())\n"
    " one.recv(100); one.sendall(HELLO); give(one.fileno())",
    "unix sockets": "for _ in range(60):\n one, two = socket.socketpair()\n"
    " give(one.fileno(), two.fileno())",
    "udp": "for _ in range(60):\n one = socket.socket(type=socket.SOCK_DGRAM); give(one.fileno())",
    "netlink": "for _ in range(60):\n one = socket.socket(16, 3, 0); give(one.fileno())",
    "the door itself": "give(*[door.fileno()] * 60)",
    "a server": "one = socket.create_server(('127.0.0.1', 0)); give(one.fileno())",
    "files, pipes and processes": "give(*os.pipe(), os.open('/etc/passwd', 0), os.open('/', 0),"
    " os.pidfd_open(os.getpid()), os.eventfd(0), os.memfd_create('x'), os.open('/dev/zero', 0))",
    "words without a gift": "door.send(b'nothing at all'); door.send(b'+')",
    "nothing": "door.send(b'')",
    "nothing, with a gift": "socket.send_fds(door, [b''], [os.pipe()[0]])",
    "the end of the door": "door.shutdown(socket.SHUT_RDWR)",
}


@pytest.mark.parametrize("gift", GIFTS.values(), ids=GIFTS.keys())
def test_a_box_may_hand_over_anything(internet: Internet, gift: str) -> None:
    """Should it ever get hold of the socket that only online.py is meant to have."""
    release = threading.Event()
    internet.answer(lambda _link: release.wait(20) and None)
    try:
        with open_egress(["allowed.example"]) as way_out:
            box = way_out.attach(Box(cwd="/"))
            script = CLIENT + HANDS_OVER + gift + "\ntime.sleep(0.2); print('given')"
            done = run(box, [*python(script), str(box.fds[0])], timeout=20)
            assert done.out == b"given\n", done
            begun = time.monotonic()
        assert time.monotonic() - begun < 1.5
        assert until(lambda: not any("_serve" in t.name for t in threading.enumerate()))
    finally:
        release.set()


TAKES_THE_DOOR = """
import ctypes, os
libc, parent = ctypes.CDLL(None, use_errno=True), os.getppid()
words = open(f"/proc/{parent}/cmdline").read().split("\\0")
fd = int(words[words.index("/cheeseless/online.py") + 1])
print(libc.syscall(438, os.pidfd_open(parent), fd, 0), os.strerror(ctypes.get_errno()))
print(libc.ptrace(16, parent, 0, 0), os.strerror(ctypes.get_errno()))
for name in ("environ", "mem"):
    try: print(name, open(f"/proc/{parent}/{name}").read(1))
    except OSError as exc: print(name, exc.strerror)
"""


def test_the_door_belongs_to_online_py() -> None:
    """It is a socket of the host: through it one could look at the host's network interfaces."""
    done, _refused = online(python(TAKES_THE_DOOR))
    assert done.out.decode().splitlines() == [
        "-1 Operation not permitted",
        "-1 Operation not permitted",
        "environ Permission denied",
        "mem Permission denied",
    ], done


# -- the proxy of this machine ---------------------------------------------------------------------


@pytest.mark.parametrize("setting", ["http://{}", "{}", "http://me:p%40ss%2Fword@{}"])
@pytest.mark.parametrize("answer", ["200 OK", "200", "403 No", "407 Proxy Authentication Required"])
def test_the_proxy_of_this_machine_is_used(
    setting: str, answer: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[bytes] = []

    def parent(listener: socket.socket) -> None:
        link, _address = listener.accept()
        with link:
            asked.append(link.recv(1000))
            link.sendall(f"HTTP/1.1 {answer}\r\n\r\nhello".encode())

    with socket.create_server(("127.0.0.1", 0)) as listener:
        monkeypatch.setenv("HTTPS_PROXY", setting.format(f"127.0.0.1:{listener.getsockname()[1]}"))
        thread = threading.Thread(target=parent, args=(listener,))
        thread.start()
        if answer.startswith("200"):
            with egress._upstream("allowed.example", 443) as link:
                assert link.recv(100) == b"hello"
        else:
            with pytest.raises(OSError, match=f"proxy of this machine refused it: .*{answer}"):
                egress._upstream("allowed.example", 443)
        thread.join()
    lines = asked[0].decode().split("\r\n")
    assert lines[:2] == ["CONNECT allowed.example:443 HTTP/1.1", "Host: allowed.example:443"]
    login = [base64.b64decode(line.split()[-1]) for line in lines if line.startswith("Proxy-Auth")]
    assert login == ([b"me:p@ss/word"] if "@" in setting else [])
