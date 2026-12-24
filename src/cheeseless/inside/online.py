"""Runs inside a box: give one command a way out through the host's allowlist.

``python online.py FD PORT -- COMMAND...`` listens on loopback and hands every connection over,
as it is, to the host's proxy at the other end of the inherited socket FD. It runs COMMAND and
exits the way a shell does.
"""

from __future__ import annotations

import ctypes
import socket
import subprocess
import sys
import threading
import time

_PR_SET_DUMPABLE = 4


def serve(listener: socket.socket, host: socket.socket) -> None:
    client: socket.socket | None = None
    while True:
        try:
            client = client or listener.accept()[0]
            socket.send_fds(host, [b"+"], [client.fileno()])
            client.close()
            client = None
        except OSError:  # too many at once, here or in another box: this one and the others wait
            time.sleep(0.1)


def main(argv: list[str]) -> int:
    fd, port, command = int(argv[0]), int(argv[1]), argv[3:]
    listener = socket.create_server(("127.0.0.1", port), backlog=64)
    host = socket.socket(fileno=fd)
    # COMMAND runs as the same user and could take FD out of this process. But FD was made outside:
    # it shows the network interfaces of the host, and two boxes could meet through it.
    ctypes.CDLL(None).prctl(_PR_SET_DUMPABLE, 0, 0, 0, 0)
    threading.Thread(target=serve, args=(listener, host), daemon=True).start()
    try:
        code = subprocess.call(command)
    except OSError as exc:
        missing = isinstance(exc, FileNotFoundError)
        sys.stderr.write(f"{command[0]}: {'command not found' if missing else exc.strerror}\n")
        return 127
    return code if code >= 0 else 128 - code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
