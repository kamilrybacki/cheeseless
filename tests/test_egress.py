"""The way out of a box. The internet is a socket of our own, so nothing here depends on it."""

from __future__ import annotations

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

from cheeseless import egress
from cheeseless.egress import open_egress
from cheeseless.sandbox import Box, Done, interpreter, run

# What a client does with the proxy, without a library that would hide it from us.
CLIENT = """
import socket, sys
link = socket.create_connection(("127.0.0.1", 3128))
link.sendall(b"CONNECT ALLOWED.example:443 HTTP/1.1\\r\\n\\r\\n")
stream = link.makefile("rb")
print(stream.readline().decode().strip())
stream.readline()
"""


def until(done: Callable[[], bool]) -> bool:
    deadline = time.monotonic() + 5
    while not done() and time.monotonic() < deadline:
        time.sleep(0.01)
    return done()


@pytest.fixture(autouse=True)
def nothing_left_behind(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """For every test here: no file, descriptor or thread outlives the proxy."""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))

    def resources() -> tuple[int, int]:
        return len(os.listdir("/proc/self/fd")), threading.active_count()

    before = resources()
    yield
    assert until(lambda: resources() == before), (before, resources(), threading.enumerate())
    assert list(tmp_path.iterdir()) == []


@pytest.fixture
def internet(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[Handler], None]]:
    """Answer every connection that leaves the machine with a function of ours."""
    with socket.create_server(("127.0.0.1", 0), backlog=64) as listener:

        def serve(handler: Handler) -> None:
            def accept() -> None:
                with suppress(OSError):
                    while True:
                        link, _address = listener.accept()
                        threading.Thread(target=answer, args=(link,), daemon=True).start()

            def answer(link: socket.socket) -> None:
                with link, suppress(OSError):
                    handler(link)

            threading.Thread(target=accept, daemon=True).start()

        address = listener.getsockname()
        monkeypatch.setattr(egress, "_upstream", lambda _h, _p: socket.create_connection(address))
        yield serve
        listener.shutdown(socket.SHUT_RDWR)


Handler = Callable[[socket.socket], None]


def online(command: Sequence[str], timeout: float = 20) -> tuple[Done, set[str]]:
    """Run ``command`` in a box that may reach allowed.example."""
    with open_egress(["Allowed.example"]) as way_out:
        done = run(way_out.attach(Box(cwd="/")), way_out.wrap(command), timeout=timeout)
        return done, way_out.refused


def python(script: str) -> list[str]:
    return [interpreter()[0], "-I", "-c", script]


def test_an_allowed_host_gets_every_byte(internet: Callable[[Handler], None]) -> None:
    def echo(link: socket.socket) -> None:
        while data := link.recv(65536):
            link.sendall(data)

    internet(echo)
    script = """
import hashlib, os, threading
data = os.urandom(3_000_000)
def send():
    link.sendall(data)
    link.shutdown(socket.SHUT_WR)
threading.Thread(target=send).start()
print(stream.read() == data)
"""
    done, refused = online(python(CLIENT + script))
    assert done.out.decode().split("\n") == ["HTTP/1.1 200 Connection established", "True", ""]
    assert refused == set()


def test_a_host_that_is_not_on_the_list_is_refused_and_remembered() -> None:
    script = """
import sys, urllib.request
for url in sys.argv[1:]:
    try:
        urllib.request.urlopen(url, timeout=5)
    except Exception as exc:
        print(exc)
"""
    urls = ["https://Elsewhere.example/x", "http://plain.example:8080/y", "http://allowed.example/"]
    done, refused = online([*python(script), *urls])
    assert done.err == b""
    first, second, third = done.out.decode().splitlines()
    assert "403" in first and "403" in second and "403" in third
    assert refused == {"elsewhere.example", "plain.example"}


def test_there_is_no_other_way_out() -> None:
    script = """
import socket
for address in (("1.1.1.1", 443), ("allowed.example", 443)):
    try:
        socket.create_connection(address, 2)
        print("connected")
    except OSError:
        print("no")
"""
    done, _refused = online(python(script))
    assert done.out == b"no\nno\n"


def test_a_server_in_the_box_is_reached_directly() -> None:
    """An agent starts the program it works on and talks to it, with the proxy variables set."""
    script = """
import http.server, os, threading, urllib.request
server = http.server.HTTPServer(("127.0.0.1", 0), http.server.SimpleHTTPRequestHandler)
threading.Thread(target=server.serve_forever, daemon=True).start()
for host in ("localhost", "127.0.0.1"):
    print(urllib.request.urlopen(f"http://{host}:{server.server_port}/etc/group").read())
print(os.environ["HTTPS_PROXY"], os.environ["https_proxy"])
"""
    done, refused = online(python(script))
    lines = done.out.decode().splitlines()
    assert lines[:2] == [r"b'agent:x:1000:\n'"] * 2
    assert lines[2] == "http://127.0.0.1:3128 http://127.0.0.1:3128"
    assert refused == set()


def test_one_side_may_stop_talking_while_the_other_goes_on(
    internet: Callable[[Handler], None],
) -> None:
    heard: queue.Queue[int] = queue.Queue()
    first = threading.Lock()

    def server(link: socket.socket) -> None:
        if first.acquire(blocking=False):
            link.sendall(b"welcome")
            link.shutdown(socket.SHUT_WR)  # and yet it listens to the end
            heard.put(sum(len(data) for data in iter(lambda: link.recv(65536), b"")))
        else:
            link.sendall(b"heard %d" % heard.get(timeout=20))

    internet(server)
    script = """
print(stream.read())
for _ in range(50):
    link.sendall(bytes(20_000))
link.shutdown(socket.SHUT_WR)
again = socket.create_connection(("127.0.0.1", 3128))
again.sendall(b"CONNECT allowed.example:443 HTTP/1.1\\r\\n\\r\\n")
print(again.makefile("rb").read().split()[-1])
"""
    done, _refused = online(python(CLIENT + script))
    assert done.out.decode().split("\n")[1:] == ["b'welcome'", "b'1000000'", ""], done


def test_many_connections_at_once(internet: Callable[[Handler], None]) -> None:
    internet(lambda link: link.sendall(link.recv(100).upper()))
    script = """
from concurrent.futures import ThreadPoolExecutor
def talk(number):
    link = socket.create_connection(("127.0.0.1", 3128))
    link.sendall(b"CONNECT allowed.example:443 HTTP/1.1\\r\\n\\r\\n")
    stream = link.makefile("rb")
    stream.readline(), stream.readline()
    link.sendall(f"number {number}".encode())
    return stream.read()
with ThreadPoolExecutor(40) as pool:
    print(set(pool.map(talk, range(200))) == {f"NUMBER {n}".encode() for n in range(200)})
"""
    done, _refused = online(python(CLIENT + script))
    assert done.out.endswith(b"True\n"), done


def test_a_silent_server_does_not_outlive_the_box(internet: Callable[[Handler], None]) -> None:
    """Whether the box ended or was stopped, nothing of ours goes on waiting for the server."""
    release = threading.Event()
    servers = set()

    def silent(_link: socket.socket) -> None:
        servers.add(threading.current_thread())
        release.wait(20)

    internet(silent)
    before = set(threading.enumerate())
    try:
        assert online(python(CLIENT))[0].code == 0
        assert online(python(CLIENT + "stream.read()"), timeout=1)[0].timed_out
        assert until(lambda: not set(threading.enumerate()) - before - servers)
        assert len(servers) == 2 and servers <= set(threading.enumerate())
    finally:
        release.set()


def test_a_box_may_hand_over_anything() -> None:
    script = """
import os, socket, sys
door = socket.socket(fileno=int(sys.argv[1]))
socket.send_fds(door, [b"+"], [os.pipe()[0]])
socket.send_fds(door, [b"+"], [os.open("/etc/passwd", os.O_RDONLY)])
door.send(b"nothing at all")
for request in (b"", b"CONNECT :x HTTP/1.1", b"GET //a.example:x"):
    ours, theirs = socket.socketpair()
    with ours:
        socket.send_fds(door, [b"+"], [theirs.fileno()])
        theirs.close()
        ours.sendall(request + b"\\r\\n\\r\\n")
        print(ours.recv(12))
"""
    with open_egress([]) as way_out:
        fd = str(way_out.attach(Box()).fds[0])
        done = run(way_out.attach(Box(cwd="/")), [*python(script), fd], timeout=20)
        assert done.out == b"b''\nb''\nb'HTTP/1.1 403'\n", done
        assert way_out.refused == {"a.example"}


def test_a_host_that_is_down(monkeypatch: pytest.MonkeyPatch) -> None:
    def down(_host: str, _port: int) -> socket.socket:
        raise TimeoutError("timed out")

    monkeypatch.setattr(egress, "_upstream", down)
    script = "print(stream.read())"
    done, refused = online(python(CLIENT + script))
    assert b"502 Bad Gateway" in done.out and b"cannot reach allowed.example" in done.out
    assert refused == set()


@pytest.mark.parametrize("setting", ["http://{}", "{}"])
@pytest.mark.parametrize("allowed", [True, False])
def test_the_proxy_of_this_machine_is_used(
    setting: str, allowed: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = []

    def parent(listener: socket.socket) -> None:
        link, _address = listener.accept()
        with link:
            asked.append(link.recv(1000).split(b"\r\n")[0])
            link.sendall(b"HTTP/1.1 %s\r\n\r\nhello" % (b"200 OK" if allowed else b"403 No"))

    with socket.create_server(("127.0.0.1", 0)) as listener:
        address = f"127.0.0.1:{listener.getsockname()[1]}"
        monkeypatch.setenv("HTTPS_PROXY", setting.format(address))
        thread = threading.Thread(target=parent, args=(listener,))
        thread.start()
        if allowed:
            with egress._upstream("allowed.example", 443) as link:
                assert link.recv(100) == b"hello"
        else:
            with pytest.raises(OSError, match="refused"):
                egress._upstream("allowed.example", 443)
        thread.join()
    assert asked == [b"CONNECT allowed.example:443 HTTP/1.1"]


def test_the_command_keeps_its_input_output_and_exit_code() -> None:
    with open_egress([]) as way_out:
        box = way_out.attach(Box(cwd="/"))
        for script, code in (("cat; echo err >&2", 0), ("exit 7", 7), ("kill -9 $$", 137)):
            done = run(box, way_out.wrap(["sh", "-c", script]), stdin=b"in", timeout=20)
            assert done.code == code
        assert run(box, way_out.wrap(["cat"]), stdin=b"in", timeout=20).out == b"in"
        done = run(box, way_out.wrap(["nope"]), timeout=20)
        assert (done.code, done.err) == (127, b"nope: command not found\n")
        assert b"Permission denied" in run(box, way_out.wrap(["/etc/passwd"]), timeout=20).err
