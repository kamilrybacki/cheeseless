"""Runs inside a box as the command ``candidate``: the program, for tests in any language.

``python candidate.py DOOR ARGS...`` hands its arguments and its input to ``command.py`` at the
other end of the socket DOOR, which has the host start the program. Then it prints and exits exactly
as the program did.
"""

from __future__ import annotations

import base64
import json
import os
import select
import socket
import sys

_IDLE = 1.0  # seconds without a word after which input that nobody ends counts as ended
_STOPPED = 124  # as with timeout(1)


def _input() -> bytes:
    """All of stdin. Some languages leave it open when they have no input, so there is a limit."""
    data = bytearray()
    try:
        while select.select([0], [], [], _IDLE)[0] and (more := os.read(0, 1 << 20)):
            data += more
    except OSError:
        pass  # it is closed, or nothing that can be read
    return bytes(data)


def _place(fd: int) -> list[int]:
    """What file or pipe this is, or nothing if it is closed."""
    try:
        info = os.fstat(fd)
    except OSError:
        return []
    return [info.st_dev, info.st_ino]


def _write(fd: int, data: bytes) -> None:
    left = memoryview(data)
    while left:
        try:
            left = left[os.write(fd, left) :]
        except BlockingIOError:
            select.select([], [fd], [])
        except OSError:
            return  # nobody wants to read more of it


def main(door: str, args: list[str]) -> int:
    places = [_place(1), _place(2)]  # before anything else is opened and gets these numbers
    given = base64.b64encode(_input()).decode()
    with socket.socket(socket.AF_UNIX) as link:
        link.connect(door)
        link.sendall(json.dumps({"args": args, "stdin": given, "places": places}).encode() + b"\n")
        with link.makefile("rb") as stream:
            answer = json.loads(stream.readline())
    for fd, place, text in zip((1, 2), places, (answer["out"], answer["err"]), strict=True):
        if place:
            _write(fd, base64.b64decode(text))
    if answer["stopped"]:
        if places[1]:
            _write(2, f"candidate: the program {answer['stopped']}\n".encode())
        return _STOPPED
    return int(answer["code"])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2:]))
