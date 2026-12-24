"""Runs inside a box: give one command a way out through the host's allowlist.

``python online.py FD PORT -- COMMAND...`` listens on loopback and hands every connection over,
as it is, to the host's proxy at the other end of the inherited socket FD. It runs COMMAND and
exits the way a shell does.
"""

from __future__ import annotations

import socket
import subprocess
import sys
import threading
import time


def serve(listener: socket.socket, host: socket.socket) -> None:
    while True:
        try:
            client, _address = listener.accept()
            with client:
                socket.send_fds(host, [b"+"], [client.fileno()])
        except OSError:  # too many at once; the others wait in the backlog
            time.sleep(0.1)


def main(argv: list[str]) -> int:
    fd, port, command = int(argv[0]), int(argv[1]), argv[3:]
    listener = socket.create_server(("127.0.0.1", port), backlog=64)
    host = socket.socket(fileno=fd)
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
