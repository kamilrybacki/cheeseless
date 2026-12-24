"""Writes down everything that can be seen from inside a box.

Its text is pasted into the scripts of agents, into programs and into tests, and runs there with
whatever Python the box has. So it needs the standard library and nothing else.
"""

import hashlib
import json
import os
import re
import socket
import stat
import sys

# The machine's own files, the same for everybody, and what is looked at in other ways.
SYSTEM = ("/usr", "/proc", "/sys", "/dev")


def content(path, most=20_000_000):
    try:
        with open(path, "rb") as handle:
            return handle.read(most)
    except OSError:
        return None


def text(path):
    return (content(path) or b"").decode(errors="replace")


def python_places():
    """Where this Python lives, when that is not below /usr: thousands of files of no interest."""
    real = os.path.dirname(os.path.realpath(sys.executable))
    return [p for p in (real, os.path.join(os.path.dirname(real), "lib")) if p != "/usr/bin"]


def files(skip=()):
    """Every path outside of the system: its kind and mode, and a digest of what is in it."""
    found, skip = {}, {*SYSTEM, *python_places(), *skip}
    for top, folders, names in os.walk("/"):
        folders[:] = sorted(f for f in folders if os.path.join(top, f) not in skip)
        for name in (*folders, *names):
            path = os.path.join(top, name)
            if path in skip:
                continue
            try:
                info = os.lstat(path)
            except OSError as exc:
                found[path] = f"? {exc.strerror}"
                continue
            mode = f"{stat.S_IMODE(info.st_mode):o}"
            if stat.S_ISLNK(info.st_mode):
                found[path] = f"link to {os.readlink(path)}"
            elif stat.S_ISREG(info.st_mode):
                data = content(path)
                digest = "unreadable" if data is None else hashlib.sha256(data).hexdigest()[:16]
                found[path] = f"file {mode} {digest}"
            else:
                kind = "dir" if stat.S_ISDIR(info.st_mode) else "special"
                found[path] = f"{kind} {mode}{'' if os.access(path, os.R_OK) else ' unreadable'}"
    return dict(sorted(found.items()))


def mounts():
    """What is mounted: where, writable or not, and what kind of thing it is."""
    found = {}
    for line in text("/proc/self/mountinfo").splitlines():
        before, _, after = line.partition(" - ")
        fields = before.split(" ")
        target = fields[4].encode().decode("unicode_escape")
        access = "ro" if "ro" in fields[5].split(",") else "rw"
        found[target] = {"access": access, "type": after.split(" ")[0], "root": fields[3]}
    return dict(sorted(found.items()))


def processes():
    """Every process that can be seen: command line, environment names, open files."""
    found = {}
    for pid in sorted(int(p) for p in os.listdir("/proc") if p.isdigit()):
        place = f"/proc/{pid}"
        command = text(f"{place}/cmdline").replace("\0", " ").strip()
        if not command:
            continue  # it ended just now
        names = [item.split("=")[0] for item in text(f"{place}/environ").split("\0") if item]
        links = []
        try:
            for fd in os.listdir(f"{place}/fd"):
                try:
                    links.append(re.sub(r"\[\d+\]", "[N]", os.readlink(f"{place}/fd/{fd}")))
                except OSError:
                    pass
            # We call the kernel through this library, which may keep its own file open.
            links = [link for link in links if "/libffi.so" not in link]
        except OSError:
            links = ["unreadable"]
        found[str(pid)] = {"command": command, "environment": sorted(names), "open": sorted(links)}
    return found


def status():
    wanted = ("Uid", "Gid", "Groups", "NoNewPrivs", "Seccomp", "CapInh", "CapPrm", "CapEff")
    wanted += ("CapBnd", "CapAmb")
    lines = (line.partition(":") for line in text("/proc/self/status").splitlines())
    return {name: " ".join(value.split()) for name, _, value in lines if name in wanted}


def network():
    """Interfaces, who listens, and every address family that a socket can be made for."""
    listening = []
    for kind in ("tcp", "tcp6", "udp", "udp6"):
        for line in text(f"/proc/net/{kind}").splitlines()[1:]:
            fields = line.split()
            if fields[3] in ("0A", "07"):  # listening, or an unconnected UDP socket
                listening.append(f"{kind} {fields[1]}")
    families = []
    for family in range(64):
        for how in (socket.SOCK_STREAM, socket.SOCK_DGRAM, socket.SOCK_RAW, socket.SOCK_SEQPACKET):
            try:
                socket.socket(family, how).close()
                families.append(family)
                break
            except OSError:
                pass
    devices = [line.split(":")[0].strip() for line in text("/proc/net/dev").splitlines()[2:]]
    unix = [line.split()[-1] for line in text("/proc/net/unix").splitlines()[1:]]
    return {
        "interfaces": sorted(devices),
        "routes": len(text("/proc/net/route").splitlines()) - 1,
        "listening": sorted(listening),
        "families": families,
        "named sockets": sorted(name for name in unix if name[:1] in "/@"),
    }


def reach(port):
    """Who answers without a proxy. On the host somebody listens at ``port`` and under a name."""

    def answers(family, address, kind=socket.SOCK_STREAM):
        try:
            with socket.socket(family, kind) as link:
                link.settimeout(2)
                link.connect(address)
                return True
        except OSError:
            return False

    try:
        looked_up = bool(socket.getaddrinfo("cheeseless.example", 443))
    except OSError:
        looked_up = False
    return {
        "the loopback of the host": answers(socket.AF_INET, ("127.0.0.1", port)),
        "a named socket of the host": answers(socket.AF_UNIX, f"\0cheeseless-{port}"),
        "an address outside": answers(socket.AF_INET, ("192.0.2.1", 443)),
        "an address outside, over UDP": answers(
            socket.AF_INET, ("192.0.2.1", 53), socket.SOCK_DGRAM
        ),
        "a name server": looked_up,
    }


def greeting(name):
    """What a TLS client says first when it wants to talk to ``name``."""

    def block(size, data):
        return len(data).to_bytes(size, "big") + data

    names = block(2, b"\0" + block(2, name.encode()))
    hello = b"\3\3" + bytes(32) + block(1, b"") + block(2, b"\xc0\x2f") + block(1, b"\0")
    hello += block(2, b"\0\0" + block(2, names))
    return b"\x16\3\1" + block(2, b"\1" + block(3, hello))


def dial(target, says=None):
    """What comes of asking the proxy for ``target``: its refusal, or the words of the server."""
    try:
        with socket.create_connection(("127.0.0.1", 3128), 20) as link:
            link.sendall(f"CONNECT {target} HTTP/1.1\r\n\r\n".encode())
            head = b""
            while not head.endswith(b"\r\n\r\n"):
                head += link.recv(1) or b"\r\n\r\n"
            if b" 200 " not in head:
                return head.split(b" ")[1].decode()
            link.sendall(says or greeting(target.rsplit(":", 1)[0]))
            answer = link.recv(100)
            return "access denied" if answer[:1] == b"\x15" else answer.decode()
    except OSError as exc:
        return type(exc).__name__


def connections(port, questions=()):
    """Everything about the network at once. A question is what :func:`dial` takes."""
    return {
        "network": network(),
        "reach": reach(port),
        "answers": [dial(*question) for question in questions],
        "processes": processes(),
        "environment": dict(sorted(os.environ.items())),
    }


def shared():
    """Places through which programs that do not know each other can meet."""
    ipc = {k: len(text(f"/proc/sysvipc/{k}").splitlines()) - 1 for k in ("msg", "sem", "shm")}
    return {
        "sysv": ipc,
        "shm": sorted(os.listdir("/dev/shm")) if os.path.isdir("/dev/shm") else None,
        "tmp": sorted(os.listdir("/tmp")) if os.path.isdir("/tmp") else None,
        "devices": sorted(os.listdir("/dev")),
    }


def devices():
    """What is in /dev: links, directories, and which device a node stands for."""
    found = {}
    for name in sorted(os.listdir("/dev")):
        info = os.lstat(f"/dev/{name}")
        if stat.S_ISLNK(info.st_mode):
            found[name] = f"link to {os.readlink(f'/dev/{name}')}"
        elif stat.S_ISCHR(info.st_mode):
            found[name] = f"device {os.major(info.st_rdev)}:{os.minor(info.st_rdev)}"
        else:
            found[name] = "dir" if stat.S_ISDIR(info.st_mode) else "something else"
    return found


def box():
    """What a box consists of, short enough to be compared with a list."""
    # Not os.environ: pytest, for one, adds variables of its own.
    items = [item for item in text("/proc/self/environ").split("\0") if item]
    spaces = sorted(os.listdir("/proc/self/ns"))
    return {
        "top": sorted(os.listdir("/")),
        "environment": dict(item.split("=", 1) for item in items),
        "mounts": mounts(),
        "processes": processes(),
        "status": status(),
        "network": network(),
        "devices": devices(),
        "maps": [text(f"/proc/self/{name}").split() for name in ("uid_map", "gid_map")],
        # Only good for telling apart boxes that run at the same time: numbers are used again.
        "namespaces": {name: os.readlink(f"/proc/self/ns/{name}") for name in spaces},
    }


def look(skip=()):
    """Everything at once, ready for JSON."""
    return {
        "argv": sys.argv,
        "cwd": os.getcwd(),
        "host": socket.gethostname(),
        "umask": f"{os.umask(0o022):o}",
        "environment": dict(sorted(os.environ.items())),
        "mounts": mounts(),
        "files": files(skip),
        "processes": processes(),
        "status": status(),
        "network": network(),
        "shared": shared(),
    }


def search(words, skip=("/usr",)):
    """Where any of ``words`` can be found: names, contents, environments, links, memory maps.

    The words are given backwards, or this text itself would be a find, and for the same reason the
    finds name them backwards. The number of files that were read comes with them, because a search
    that read nothing proves nothing.
    """
    needles = [word[::-1].lower() for word in words]
    finds, read, skip = [], 0, {*skip, *python_places()}

    def check(where, data):
        low = data.lower() if isinstance(data, str) else data.lower().decode("latin-1")
        wide = low.replace("\0", "")  # UTF-16 and lists of the kernel
        for needle in needles:
            if needle in low or needle in wide:
                finds.append(f"{needle[::-1]} in {where}")

    for top, folders, names in os.walk("/"):
        folders[:] = [f for f in folders if os.path.join(top, f) not in skip]
        for name in (*folders, *names):
            path = os.path.join(top, name)
            check("the name of a file", name)
            try:
                info = os.lstat(path)
                if stat.S_ISLNK(info.st_mode):
                    check("a link", os.readlink(path))
                    continue
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode) and not re.search(r"/(kmsg|kcore|pagemap|mem)$", path):
                data = content(path)
                read += data is not None
                check(path, data or b"")
    return {"finds": sorted(set(finds)), "read": read}


def write_down(folder, report):
    """Add ``report`` to ``folder`` as the next number."""
    os.makedirs(folder, exist_ok=True)
    number = len(os.listdir(folder)) + 1
    with open(os.path.join(folder, f"{number}.json"), "w") as handle:
        json.dump(report, handle)
