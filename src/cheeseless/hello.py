"""The first message of a TLS client, read just far enough to know which server it asks for.

The list of hosts knows names. A CONNECT request names one, and so does the ClientHello that
follows it in the clear; a machine that serves many sites goes by the second. So the proxy reads
that message before it passes anything on. It changes nothing and decrypts nothing.

Everything has to be exactly as RFC 8446 and RFC 6066 want it. Whatever is not could mean one
thing here and another to the server.
"""

from __future__ import annotations

import re
from collections.abc import Callable

_HANDSHAKE, _CLIENT_HELLO, _SERVER_NAME, _HOST_NAME = 22, 1, 0, 0
_HIDDEN = {0xFE0D, 0xFFCE}  # encrypted ClientHello, and what it was before: the real name is inside
_RECORD_LIMIT = 16384
_LIMIT = 65536  # for all of it; real ones have 200 to 2000 bytes
_BROKEN = "with a broken TLS greeting"


class NotAllowed(ValueError):
    """Not a message that openly names one server. Says how it came, or "" if nothing did."""


class _Bytes:
    """Reads from the front. Whoever wants more than there is gets an error, not less."""

    def __init__(self, data: bytes) -> None:
        self._data, self._at = data, 0

    def __bool__(self) -> bool:
        return self._at < len(self._data)

    def take(self, count: int) -> bytes:
        part = self._data[self._at : self._at + count]
        if len(part) < count:
            raise NotAllowed(_BROKEN)
        self._at += count
        return part

    def number(self, size: int) -> int:
        return int.from_bytes(self.take(size))

    def block(self, size: int) -> _Bytes:
        """A part that starts with its length, a number of ``size`` bytes."""
        return _Bytes(self.take(self.number(size)))

    def rest(self) -> bytes:
        return self.take(len(self._data) - self._at)


def read(receive: Callable[[int], bytes]) -> bytes:
    """All records of the client's first message, as they came: it may be split into several.

    ``receive`` returns at most as many bytes as it is asked for, and none at the end.
    """
    raw = message = b""
    while len(message) < 4 or len(message) < 4 + int.from_bytes(message[1:4]):
        head = _exactly(receive, 5, nothing=_BROKEN if raw else "")
        size = int.from_bytes(head[3:])
        if head[0] != _HANDSHAKE or head[1] != 3 or not 0 < size <= _RECORD_LIMIT:
            raise NotAllowed(_BROKEN if raw else "without TLS")
        body = _exactly(receive, size)
        raw, message = raw + head + body, message + body
        if message[0] != _CLIENT_HELLO or len(raw) > _LIMIT:
            raise NotAllowed(_BROKEN)
    return raw


def _exactly(receive: Callable[[int], bytes], count: int, nothing: str = _BROKEN) -> bytes:
    """``count`` bytes. ``nothing`` is what it means when not even the first of them comes."""
    data = b""
    while len(data) < count:
        if not (more := receive(count - len(data))):
            raise NotAllowed(_BROKEN if data else nothing)
        data += more
    return data


def server_name(raw: bytes) -> str | None:
    """The one server that the message in these records asks for, or None if it names none."""
    records, parts = _Bytes(raw), []
    while records:
        records.take(3)
        parts.append(records.block(2).rest())
    message = _Bytes(b"".join(parts))
    message.take(1)
    hello = message.block(3)
    hello.take(2 + 32)  # version, random
    for size in (1, 2, 1):  # session id, cipher suites, compression methods
        hello.block(size)
    extensions = hello.block(2) if hello else _Bytes(b"")
    if message or hello:  # there is more behind the end, for whoever might look there
        raise NotAllowed(_BROKEN)
    found: dict[int, _Bytes] = {}
    while extensions:
        kind, value = extensions.number(2), extensions.block(2)
        if kind in found:  # which of them counts?
            raise NotAllowed(_BROKEN)
        found[kind] = value
    if _HIDDEN & found.keys():
        raise NotAllowed("with an encrypted server name")
    if _SERVER_NAME not in found:
        return None
    names = found[_SERVER_NAME].block(2)
    kind, name = names.number(1), names.block(2).rest()
    if kind != _HOST_NAME or names or found[_SERVER_NAME]:
        raise NotAllowed(_BROKEN)
    if not re.fullmatch(rb"[A-Za-z0-9._-]{1,253}", name):
        raise NotAllowed(_BROKEN)
    return name.decode().lower()
