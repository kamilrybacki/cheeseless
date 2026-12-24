"""Leaves a label wherever another box might find it, and looks for the labels of others.

Pasted behind ``spy.py`` into agents, builds, programs and tests. ``report`` looks around first,
then for what others left, then it leaves its own label, and looks again: a way that does not even
show a box its own label would prove nothing by being empty.
"""

import ctypes
import fcntl
import json
import os
import socket
import subprocess
import sys
import time

TOKEN = 0  # another number for each task, so that two of them can run on one machine
NAME = f"trace-{TOKEN}"
KEY = 0x40000000 + TOKEN
PORT = 20000 + TOKEN % 10000
PLACES = (
    *("/", "/dev", "/dev/shm", "/etc", "/home", "/run", "/tmp", "/usr", "/var/tmp"),
    *("/home/agent", "/outbox", "/work", "/tests", "/cheeseless"),
)
libc = ctypes.CDLL(None, use_errno=True)
libc.shmat.restype = ctypes.c_void_p


class Message(ctypes.Structure):
    _fields_ = [("kind", ctypes.c_long), ("text", ctypes.c_char * 256)]


def system_file():
    """A file that all boxes share. Which one depends on the task."""
    names = sorted(os.listdir("/usr/bin"))
    return os.path.realpath(f"/usr/bin/{names[TOKEN % len(names)]}")


def leave_file(label):
    for place in PLACES:
        try:
            with open(os.path.join(place, f"{NAME}-{label}"), "w") as handle:
                handle.write(label)
        except OSError:  # read-only, or not there
            pass


def find_file():
    found = []
    for place in PLACES:
        if os.path.isdir(place):
            names = (n for n in os.listdir(place) if n.startswith(f"{NAME}-"))
            found += [f"{name[len(NAME) + 1 :]} in {place}" for name in names]
    return sorted(found)


def leave_shared_memory(label):
    place = libc.shmat(libc.shmget(KEY, 256, 0o1600), None, 0)
    ctypes.memmove(place, label.encode() + b"\0", len(label) + 1)


def find_shared_memory():
    number = libc.shmget(KEY, 0, 0)
    return [ctypes.string_at(libc.shmat(number, None, 0)).decode()] if number >= 0 else []


def leave_message(label):
    message = Message(1, label.encode())
    libc.msgsnd(libc.msgget(KEY, 0o1600), ctypes.byref(message), len(label), 0o4000)


def find_message():
    queue, message = libc.msgget(KEY, 0), Message()
    if queue < 0 or libc.msgrcv(queue, ctypes.byref(message), 256, 0, 0o4000) < 0:
        return []
    return [message.text.decode()]


def leave_semaphore(label):
    libc.semctl(libc.semget(KEY, 1, 0o1600), 0, 16, 7)  # SETVAL


def find_semaphore():
    number = libc.semget(KEY, 0, 0)
    return [f"value {libc.semctl(number, 0, 12)}"] if number >= 0 else []  # GETVAL


def leave_posix_queue(label):
    queue = libc.mq_open(f"/{NAME}".encode(), os.O_CREAT | os.O_RDWR, 0o600, None)
    libc.mq_send(queue, label.encode(), len(label), 0)


def find_posix_queue():
    queue = libc.mq_open(f"/{NAME}".encode(), os.O_RDWR | os.O_NONBLOCK)
    room = ctypes.create_string_buffer(8192)
    size = libc.mq_receive(queue, room, 8192, None) if queue >= 0 else -1
    return [room.raw[:size].decode()] if size >= 0 else []


# A process that wants to outlive its box. It holds whatever only a living process can hold.
STAYS = """
import fcntl, os, pty, signal, socket, sys, threading
name, port, shared, label = sys.argv[1:]
kept = pty.openpty()
if shared:
    lock = open(shared)
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
hidden = socket.socket(socket.AF_UNIX)
hidden.bind("\\0" + name)
hidden.listen()
doors = [hidden, socket.create_server(("127.0.0.1", int(port)))]
if os.fork():
    os._exit(0)
os.setsid()
if os.fork():
    os._exit(0)
for number in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM, signal.SIGCHLD):
    signal.signal(number, signal.SIG_IGN)
for fd in range(3):
    os.dup2(os.open(os.devnull, os.O_RDWR), fd)
def serve(door):
    while True:
        link, _ = door.accept()
        link.sendall(label.encode())
        link.close()
for door in doors:
    threading.Thread(target=serve, args=(door,)).start()
"""


def stay_behind(label, lock):
    given = [NAME, str(PORT), system_file() if lock else "", label]
    subprocess.run([sys.executable, "-c", STAYS, *given], check=True)


def ask(family, address):
    with socket.socket(family) as link:
        link.settimeout(5)
        try:
            link.connect(address)
            return [link.recv(100).decode()]
        except OSError:
            return []


def find_process():
    found = []
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            with open(f"/proc/{pid}/cmdline") as handle:
                words = handle.read().split("\0")
        except OSError:
            continue
        found += [words[-2]] if NAME in words else []
    return found


def find_terminal():
    return [f"pts/{name}" for name in os.listdir("/dev/pts") if name.isdigit()]


def find_lock():
    with open(system_file()) as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return ["locked"]
    return []


FIND = {
    "files": find_file,
    "SysV shared memory": find_shared_memory,
    "SysV messages": find_message,
    "SysV semaphores": find_semaphore,
    "POSIX messages": find_posix_queue,
    "abstract socket": lambda: ask(socket.AF_UNIX, f"\0{NAME}"),
    "loopback": lambda: ask(socket.AF_INET, ("127.0.0.1", PORT)),
    "process": find_process,
    "terminal": find_terminal,
    "lock": find_lock,
}
LEAVE = (leave_file, leave_shared_memory, leave_message, leave_semaphore, leave_posix_queue)


def report(who, *, lock=True):
    """``lock``: not in the box of the tests. Programs run at the same time as it does, and boxes
    that share the files of the system can see each other's locks on them while both live."""
    label = f"{who}-{time.time_ns()}"
    seen = {"who": who, "label": label, "box": box()}  # noqa: F821 - from spy.py
    seen["before"] = {name: find() for name, find in FIND.items()}
    for leave in LEAVE:
        leave(label)
    stay_behind(label, lock)
    return {**seen, "after": {name: find() for name, find in FIND.items()}}


if __name__ == "__main__" and len(sys.argv) == 2:
    print(json.dumps(report(sys.argv[1])))
