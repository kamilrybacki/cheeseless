"""The way out of a box: a CONNECT proxy that knows a list of host names.

It never looks inside a connection. Nothing needs inspecting: the hidden tests exist only in
the host's state directory until the task is published, so a box holds nothing to leak and
the network holds nothing to fetch. The list keeps agents off everything else. It counts twice:
for the request, and for the name in the TLS greeting that comes next, see ``hello.py``.

A program in the box connects to its own loopback, and ``inside/online.py`` hands the connection
over to this module through a socket that the box inherits. There is no file to leave behind.
"""

from __future__ import annotations

import ipaddress
import os
import socket
import threading
from base64 import b64encode
from collections.abc import Iterable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import replace
from pathlib import Path
from urllib.parse import SplitResult, unquote, urlsplit

from cheeseless import hello
from cheeseless.sandbox import INSIDE, Box, Mount, interpreter

PORT = 3128
_HTTPS = 443
_CONNECT_TIMEOUT = 30
_PATIENCE = 30  # seconds for a client to say the next word, until its TLS greeting is complete
_HEAD_LIMIT = 16384
_LINKS_LIMIT = 512  # connections at once, counted on both sides
_REFUSED_LIMIT = 50  # a box decides how many there are, and what is in them
_ACCESS_DENIED = bytes((21, 3, 3, 0, 2, 2, 49))  # a TLS alert, which clients put into plain words


class Egress:
    """A running proxy. ``refused`` collects what something asked for and did not get."""

    def __init__(self, hosts: Iterable[str], door: socket.socket) -> None:
        self.refused: set[str] = set()
        self._places = {_place(host) for host in hosts}
        self._door = door  # the end that boxes inherit
        self._links: set[socket.socket] = set()  # what is open now, on both sides

    def attach(self, box: Box) -> Box:
        """``box`` with the way out, and the usual variables pointing at it."""
        proxy = f"http://127.0.0.1:{PORT}"
        env = dict.fromkeys(("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"), proxy)
        env["NO_PROXY"] = "localhost,127.0.0.1,::1"  # servers that run in the box itself
        env |= {k.lower(): v for k, v in env.items()}
        _python, needed = interpreter()
        script = Mount(Path(__file__).parent / "inside" / "online.py", f"{INSIDE}/online.py")
        ours = (*needed, script)
        mounts = (*box.mounts, *(m for m in ours if m not in box.mounts))
        fds = (*box.fds, self._door.fileno())
        return replace(box, mounts=mounts, env={**env, **box.env}, fds=fds)

    def wrap(self, command: Iterable[str]) -> list[str]:
        """The command line that starts ``command`` in an attached box."""
        python, _mounts = interpreter()
        fd = str(self._door.fileno())
        return [python, "-IS", f"{INSIDE}/online.py", fd, str(PORT), "--", *command]

    def _welcome(self, visitors: socket.socket) -> None:
        """Serve every connection that the boxes hand over, until ``visitors`` is shut down."""
        while True:
            data, fds, _flags, _address = socket.recv_fds(visitors, 1, 1)
            for client in filter(None, map(_connection, fds)):
                if len(self._links) < _LINKS_LIMIT:
                    self._links.add(client)
                    threading.Thread(target=self._serve, args=(client,), daemon=True).start()
                else:
                    client.close()
            if not data:
                return

    def _serve(self, client: socket.socket) -> None:
        with client, suppress(OSError, ValueError):  # what breaks here is the agent's business
            client.settimeout(_PATIENCE)
            method, target, *_ = (*_head(client).decode("latin-1").split(" ", 2), "", "")
            address = _address_of(target)
            host, port = address.hostname, address.port or _HTTPS
            if host and (host, port) not in self._places:
                place = host if port == _HTTPS else f"{host}:{port}"
                self._refuse(place)
                _answer(client, "403 Forbidden", f"{place} is not on this task's allowlist")
            elif host and method != "CONNECT":
                _answer(client, "403 Forbidden", "only HTTPS (CONNECT) is available")
            elif host:
                self._connect(client, host, port)
        self._links.discard(client)

    def _connect(self, client: socket.socket, host: str, port: int) -> None:
        try:
            upstream = _upstream(host, port)
        except OSError as exc:
            _answer(client, "502 Bad Gateway", f"cannot reach {host}: {exc}")
            return
        self._links.add(upstream)
        with upstream, suppress(OSError):
            client.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
            if greeting := self._greeting(client, host):
                for link in (client, upstream):
                    link.settimeout(None)
                upstream.sendall(greeting)
                back = threading.Thread(target=_pump, args=(upstream, client), daemon=True)
                back.start()
                _pump(client, upstream)
                back.join()
        self._links.discard(upstream)

    def _greeting(self, client: socket.socket, host: str) -> bytes:
        """The start of a TLS connection to ``host`` and to nobody else, or nothing."""
        try:
            greeting = hello.read(client.recv)
            name = hello.server_name(greeting)
            if name == host or (name is None and _is_address(host)):  # TLS never names those
                return greeting
            why = f"{name} by way of {host}" if name else f"{host} without a server name"
        except (hello.NotAllowed, TimeoutError) as exc:
            how = "without TLS" if isinstance(exc, TimeoutError) else str(exc)
            why = f"{host} {how}" if how else ""
        if why:
            self._refuse(why)
        client.sendall(_ACCESS_DENIED)
        return b""

    def _refuse(self, what: str) -> None:
        if len(self.refused) < _REFUSED_LIMIT:
            self.refused.add("".join(c if c.isprintable() else " " for c in what[:200]))

    def _hang_up(self) -> None:
        """End what is still connected. A server may be silent, and a box may have handed over both
        ends of a connection: either would keep its threads here for good."""
        for link in list(self._links):
            with suppress(OSError):
                link.shutdown(socket.SHUT_RDWR)


def _connection(fd: int) -> socket.socket | None:
    """The TCP connection behind ``fd``. A box can hand over anything."""
    try:
        client = socket.socket(fileno=fd)
    except OSError:
        os.close(fd)
        return None
    if (client.family, client.type) == (socket.AF_INET, socket.SOCK_STREAM):
        return client
    client.close()
    return None


def _place(setting: str) -> tuple[str, int]:
    """A name, or a name and a port. Without one it is the port of HTTPS."""
    address = _address_of(setting)
    return address.hostname or "", address.port or _HTTPS


def _is_address(host: str) -> bool:
    with suppress(ValueError):
        return bool(ipaddress.ip_address(host))
    return False


def _address_of(text: str) -> SplitResult:
    """A URL, or the bare ``host:port`` of CONNECT and of some proxy settings."""
    return urlsplit(text if "//" in text else f"//{text}")


def _upstream(host: str, port: int) -> socket.socket:
    """Connect directly, or through the proxy this machine itself is configured to use."""
    parent = _address_of(os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy") or "")
    if not parent.hostname:
        return socket.create_connection((host, port), _CONNECT_TIMEOUT)
    link = socket.create_connection((parent.hostname, parent.port or 80), _CONNECT_TIMEOUT)
    head = f"CONNECT {host}:{port} HTTP/1.1\r\nHost: {host}:{port}\r\n"
    if parent.username:
        login = f"{unquote(parent.username)}:{unquote(parent.password or '')}"
        head += f"Proxy-Authorization: Basic {b64encode(login.encode()).decode()}\r\n"
    link.sendall(f"{head}\r\n".encode())
    status = _head(link).split(b"\r\n", 1)[0].decode("latin-1")
    if " 200 " not in f"{status} ":
        link.close()
        raise OSError(f"the proxy of this machine refused it: {status[:100]}")
    return link


def _head(link: socket.socket) -> bytes:
    data = b""
    while b"\r\n\r\n" not in data and len(data) < _HEAD_LIMIT:
        chunk = link.recv(1)
        if not chunk:
            break
        data += chunk
    return data


def _answer(client: socket.socket, status: str, why: str) -> None:
    body = f"cheeseless: {why}\n".encode()
    head = f"HTTP/1.1 {status}\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n"
    client.sendall(head.encode() + body)


def _pump(source: socket.socket, target: socket.socket) -> None:
    """Copy one direction, and pass its end on: the other direction may still have a lot to say."""
    with suppress(OSError):
        while data := source.recv(65536):
            target.sendall(data)
    with suppress(OSError):
        target.shutdown(socket.SHUT_WR)


@contextmanager
def open_egress(hosts: Iterable[str]) -> Iterator[Egress]:
    visitors, door = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    egress = Egress(hosts, door)
    with visitors, door:
        doorman = threading.Thread(target=egress._welcome, args=(visitors,), daemon=True)
        doorman.start()
        try:
            yield egress
        finally:
            visitors.shutdown(socket.SHUT_RDWR)
            doorman.join()
            egress._hang_up()
