"""The reader of TLS greetings, against what OpenSSL says and against how OpenSSL reads it."""

from __future__ import annotations

import random
import ssl
import struct
from collections.abc import Callable
from typing import Any

import pytest

from cheeseless import hello
from cheeseless.hello import NotAllowed


def greeting(name: str | None = "allowed.example", **how: Any) -> bytes:
    """What a client says first, before it has heard anything."""
    context = ssl.create_default_context()
    context.check_hostname = name is not None
    context.set_alpn_protocols(how.get("alpn", []))
    context.maximum_version = how.get("version", ssl.TLSVersion.MAXIMUM_SUPPORTED)
    incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
    client = context.wrap_bio(incoming, outgoing, server_hostname=name)
    with pytest.raises(ssl.SSLWantReadError):
        client.do_handshake()
    return outgoing.read()


def source(data: bytes, most: int = 1 << 20) -> Callable[[int], bytes]:
    """``recv`` of a connection that brings ``data`` in pieces of at most ``most`` bytes."""
    left = [data]

    def receive(count: int) -> bytes:
        part, left[0] = left[0][: min(count, most)], left[0][min(count, most) :]
        return part

    return receive


def message(raw: bytes) -> bytes:
    """The handshake message in these records."""
    found, at = b"", 0
    while at < len(raw):
        size = int.from_bytes(raw[at + 3 : at + 5])
        found, at = found + raw[at + 5 : at + 5 + size], at + 5 + size
    return found


def records(text: bytes, size: int = 16384, version: int = 0x0301) -> bytes:
    parts = (text[i : i + size] for i in range(0, len(text), size))
    return b"".join(struct.pack(">BHH", 22, version, len(part)) + part for part in parts)


def block(size: int, data: bytes) -> bytes:
    return len(data).to_bytes(size) + data


def extension(kind: int, data: bytes) -> bytes:
    return kind.to_bytes(2) + block(2, data)


def named(*names: bytes, kind: int = 0) -> bytes:
    return extension(0, block(2, b"".join(bytes([kind]) + block(2, name) for name in names)))


def by_hand(*extensions: bytes, tail: bytes = b"", inner: bytes = b"") -> bytes:
    """A greeting with exactly these extensions. It would do for TLS 1.2."""
    body = b"\3\3" + bytes(32) + block(1, b"") + block(2, b"\xc0\x2f\xc0\x30") + block(1, b"\0")
    body += block(2, b"".join(extensions)) + inner
    return b"\1" + block(3, body) + tail


def asked(raw: bytes) -> str | None:
    return hello.server_name(hello.read(source(raw)))


# -- what real clients send ------------------------------------------------------------------


def test_the_name_and_every_byte() -> None:
    raw = greeting("Allowed.Example")
    receive = source(raw + b"what comes next")
    assert hello.read(receive) == raw
    assert receive(100) == b"what comes next"
    assert hello.server_name(raw) == "allowed.example"


@pytest.mark.parametrize("version", [ssl.TLSVersion.TLSv1_2, ssl.TLSVersion.TLSv1_3])
def test_old_and_new_versions(version: ssl.TLSVersion) -> None:
    assert asked(greeting(version=version)) == "allowed.example"


def test_no_name_and_an_address() -> None:
    assert asked(greeting(None)) is None
    assert asked(greeting("192.0.2.7")) is None  # RFC 6066: an address is never sent
    assert asked(records(by_hand())) is None


@pytest.mark.parametrize("piece", [1, 2, 7, 1000])
@pytest.mark.parametrize("size", [1, 3, 4, 5, 100, 1500])
def test_any_number_of_records_and_segments(size: int, piece: int) -> None:
    raw = records(message(greeting()), size)
    assert hello.read(source(raw, piece)) == raw
    assert hello.server_name(raw) == "allowed.example"


def test_a_very_long_greeting() -> None:
    raw = greeting(alpn=[f"protocol-{n:04}-{'x' * 200}" for n in range(200)])
    assert len(raw) > 40_000 and raw.count(b"\x16\x03\x01") >= 3  # OpenSSL needs three records
    assert asked(raw) == "allowed.example"
    with pytest.raises(NotAllowed):
        asked(records(by_hand(GOOD, extension(21, bytes(65_500)))))


# -- what is not allowed -----------------------------------------------------------------------

GOOD = named(b"allowed.example")
WRONG = {
    "two names in one list": by_hand(named(b"allowed.example", b"evil.example")),
    "two lists": by_hand(GOOD, named(b"evil.example")),
    "the same list twice": by_hand(GOOD, GOOD),
    "another extension twice": by_hand(GOOD, extension(5, b""), extension(5, b"")),
    "a name of another type": by_hand(named(b"allowed.example", kind=1)),
    "an empty list": by_hand(extension(0, block(2, b""))),
    "an empty extension": by_hand(extension(0, b"")),
    "an empty name": by_hand(named(b"")),
    "a NUL": by_hand(named(b"allowed.example\0.evil.example")),
    "a space": by_hand(named(b"allowed.example evil.example")),
    "a new line": by_hand(named(b"allowed.example\nNext: approve")),
    "not ASCII": by_hand(named("ällowed.example".encode())),
    "a very long name": by_hand(named(b"a" * 254)),
    "bytes behind the list": by_hand(extension(0, block(2, b"\0" + block(2, b"a.b")) + b"x")),
    "bytes behind the extensions": by_hand(GOOD, inner=b"x"),
    "bytes behind the message": by_hand(GOOD, tail=b"x"),
    "a second greeting behind it": by_hand(GOOD, tail=by_hand(named(b"evil.example"))),
    "encrypted": by_hand(GOOD, extension(0xFE0D, bytes(200))),
    "encrypted, the old way": by_hand(GOOD, extension(0xFFCE, bytes(200))),
    "another message": b"\2" + by_hand(GOOD)[1:],
    "a length that is too short": b"\1" + block(3, by_hand(GOOD)[4:-1]) + by_hand(GOOD)[-1:],
}


@pytest.mark.parametrize("text", WRONG.values(), ids=WRONG.keys())
@pytest.mark.parametrize("size", [16384, 10])
def test_a_greeting_that_could_mean_two_things(text: bytes, size: int) -> None:
    with pytest.raises(NotAllowed):
        asked(records(text, size))


@pytest.mark.parametrize(
    "raw",
    [
        b"GET / HTTP/1.1\r\nHost: allowed.example\r\n\r\n",
        b"SSH-2.0-OpenSSH_9.6\r\n",
        b"CONNECT evil.example:443 HTTP/1.1\r\n\r\n",
        b"\x80\x2e\x01\x03\x01\x00\x15\x00\x00\x00\x10" + bytes(60),  # SSL 2
        b"\x17\x03\x03\x00\x05hello" + bytes(60),  # data without a greeting
        b"\x15\x03\x01\x00\x02\x02\x28" + bytes(60),
        b"\x16\x02\x01\x00\x05hello" + bytes(60),
        b"\x16\x03\x01\x00\x00" + bytes(60),  # empty records could go on for ever
        b"\x16\x03\x01\x40\x01" + bytes(20000),  # longer than a record may be
        records(message(greeting()))[:-1],
        records(b"\1\xff\xff\xff" + bytes(100_000)),
        records(b"\1\xff\xff\xff" + bytes(100_000), 1),
    ],
)
def test_something_else(raw: bytes) -> None:
    with pytest.raises(NotAllowed) as error:
        asked(raw)
    assert str(error.value)


def test_a_client_that_leaves_without_a_word_is_no_news() -> None:
    with pytest.raises(NotAllowed) as error:
        hello.read(source(b""))
    assert str(error.value) == ""


def test_cut_off_anywhere() -> None:
    raw = records(message(greeting()), 700)
    for end in range(1, len(raw)):
        with pytest.raises(NotAllowed, match="broken"):
            hello.read(source(raw[:end]))
        with pytest.raises(NotAllowed):
            hello.server_name(raw[:end])


# -- the same question to somebody else ----------------------------------------------------------


def openssl_reads(raw: bytes) -> object:
    """The name that a server with OpenSSL sees in a greeting, or "refused" if it takes none."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    heard: list[str | None] = []

    def note(_server: object, name: str | None, _context: object) -> int:
        heard.append(name and name.lower())
        return ssl.ALERT_DESCRIPTION_INTERNAL_ERROR  # that is all we wanted to know

    context.sni_callback = note
    incoming, outgoing = ssl.MemoryBIO(), ssl.MemoryBIO()
    incoming.write(raw)
    with pytest.raises(ssl.SSLError):
        context.wrap_bio(incoming, outgoing, server_side=True).do_handshake()
    return heard[0] if heard else "refused"


def test_openssl_never_reads_another_name() -> None:
    """Change a greeting at random. Whatever still passes here has the same name for OpenSSL."""
    chance = random.Random(7)
    bases = [message(greeting()), message(greeting(version=ssl.TLSVersion.TLSv1_2)), by_hand(GOOD)]
    two = by_hand(GOOD, extension(16, block(2, block(1, b"http/1.1"))), named(b"evil.example"))
    bases += [two, by_hand(named(b"allowed.example", b"evil.example"))]
    assert openssl_reads(records(bases[0])) == "allowed.example"
    passed = same = 0
    for _ in range(10_000):
        text = bytearray(chance.choice(bases))
        for _ in range(chance.choice((0, 1, 1, 1, 2, 3))):
            at = chance.randrange(len(text))
            match chance.randrange(5):
                case 0:
                    text[at] = chance.randrange(256)
                case 1:
                    text[at] = (text[at] + chance.choice((-1, 1))) % 256
                case 2:
                    del text[at : at + chance.randrange(1, 5)]
                case 3:
                    text[at:at] = chance.randbytes(chance.randrange(1, 5))
                case 4:  # swap in a piece from somewhere else
                    other = chance.randrange(len(text))
                    text[at : at + 20] = text[other : other + 20]
        raw = records(bytes(text), chance.choice((16384, 16384, 50, 300)))
        try:
            ours = asked(raw)
        except NotAllowed:
            continue
        passed += 1
        theirs = openssl_reads(raw)
        same += ours == theirs
        assert theirs in (ours, "refused"), (ours, theirs, raw.hex())
    assert passed > 1000 and same > 500, (passed, same)
