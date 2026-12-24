"""The one way anything that is not the host gets to run: a bubblewrap box.

Agents, builds, the hidden tests and the program under test all use the same wrapper. They
differ only in what is mounted. Every box has its own user, PID, IPC, UTS and network
namespaces, no capabilities, a clean environment and a loopback with nothing behind it. The parts
of the kernel that know no namespaces are out of reach, see ``seccomp.py``.

Paths inside are fixed (``/work``, ``/home/agent``), so an agent's session, a virtualenv and
the built program all see the same absolute paths in every box they appear in.

A box that could not start raises :class:`SandboxError`. That is never a test result: the
caller must be able to tell "your program is wrong" from "this machine is".

When a run is over, everything it started is gone and nothing of it is left on this machine.
"""

from __future__ import annotations

import errno
import os
import platform
import re
import resource
import select
import selectors
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator, Mapping, Sequence
from contextlib import ExitStack, contextmanager, suppress
from dataclasses import dataclass, field, replace
from functools import cache
from pathlib import Path
from typing import IO, Literal

from cheeseless import seccomp

WORK = "/work"
HOME = "/home/agent"
INSIDE = "/cheeseless"  # our own scripts that run inside a box
BASE_PATH = "/usr/local/bin:/usr/bin:/bin"
OUTPUT_LIMIT = 16 * 1024 * 1024
NOT_FOUND = 127
_TMP_BYTES = str(1024 * 1024 * 1024)
_LAST_BREATH_MS = 10_000  # how long a killed box may take to be gone
_SYSTEM = ("/bin", "/sbin", "/lib", "/lib32", "/lib64")
_ETC = (
    *("/etc/alternatives", "/etc/ld.so.cache", "/etc/localtime", "/etc/nsswitch.conf"),
    # Certificates, and never the directories around them: those hold private keys as well.
    *("/etc/ssl/certs", "/etc/ssl/cert.pem", "/etc/ssl/openssl.cnf", "/etc/ca-certificates"),
    *(
        "/etc/pki/ca-trust",
        "/etc/pki/tls/certs",
        "/etc/pki/tls/cert.pem",
        "/etc/pki/tls/openssl.cnf",
    ),
)
_DEVICES = tuple(f"/dev/{name}" for name in ("null", "zero", "full", "random", "urandom", "tty"))
_FILES = {  # programs such as Node fail when the current user has no entry
    "/etc/passwd": f"agent:x:1000:1000:agent:{HOME}:/bin/bash\n",
    "/etc/group": "agent:x:1000:\n",
    "/etc/hosts": "127.0.0.1 localhost box\n::1 localhost\n",
}


class SandboxError(RuntimeError):
    """The box itself failed: a problem of this machine, not of what was meant to run."""


class NotStarted(SandboxError):
    """The box works, but its command does not exist or is nothing Linux can start."""


@dataclass(frozen=True, slots=True)
class Mount:
    """``scratch`` is writable inside, and whatever is written there is thrown away."""

    source: Path
    target: str
    mode: Literal["ro", "rw", "scratch"] = "ro"


@dataclass(frozen=True, slots=True)
class Box:
    mounts: tuple[Mount, ...] = ()
    env: Mapping[str, str] = field(default_factory=dict)
    path: tuple[str, ...] = ()
    cwd: str = WORK
    fds: tuple[int, ...] = ()  # descriptors of ours that its command inherits


@dataclass(frozen=True, slots=True)
class Done:
    code: int
    out: bytes = b""
    err: bytes = b""
    timed_out: bool = False
    flooded: bool = False  # stopped because it printed more than the limit
    copying: float = field(default=0.0, compare=False)  # seconds, see _materialised


def seen_by_all(path: Path) -> bool:
    """Is ``path`` in the part of this machine that every box shows?"""
    shown = (Path(top).resolve() for top in ("/usr", *_SYSTEM))
    return any(path.resolve().is_relative_to(top) for top in shown)


def clear(path: Path) -> None:
    """Remove whatever is at ``path``. An agent may have been there: links are not followed, and
    directories may be locked, or nested deeper than Python can go."""
    if path.is_dir() and not path.is_symlink():
        subprocess.run(["chmod", "-R", "u+rwx", "--", path], capture_output=True)
    done = subprocess.run(["rm", "-rf", "--", path], capture_output=True)
    if done.returncode != 0:
        raise OSError(f"cannot remove {path}: {done.stderr.decode(errors='replace').strip()}")


@contextmanager
def scratch(parent: Path | None = None, prefix: str = "tmp") -> Iterator[Path]:
    """A directory for a while. What runs in it may dig deeper than ``tempfile`` can clean up."""
    place = Path(tempfile.mkdtemp(prefix=prefix, dir=parent))
    try:
        yield place
    finally:
        clear(place)


def find_bwrap() -> str:
    found = shutil.which("bwrap")
    if found is None:
        raise SandboxError("bubblewrap is not installed (try: sudo apt install bubblewrap)")
    return found


def interpreter() -> tuple[str, tuple[Mount, ...]]:
    """The Python this runs on, and the mounts it needs inside a box.

    The real one, not a virtualenv, whose links may lead anywhere. And only its ``bin`` and
    ``lib``: a Python installed into ``~/.local`` shares that directory with cheeseless's own
    state, hidden tests included.
    """
    python = Path(sys.executable).resolve()
    needed = () if python.is_relative_to("/usr") else (python.parent, python.parent.parent / "lib")
    return str(python), tuple(Mount(p, str(p)) for p in needed)


def _options(box: Box) -> list[str]:
    args = ["--unshare-all", "--unshare-user", "--disable-userns", "--die-with-parent"]
    # Its own session, so that a program which signals its process group (kill(0), kill(-1)) ends
    # itself and not bubblewrap: its exit code is then an ordinary result, and the coder is told
    # that its program is wrong rather than the operator that this machine is. It also keeps a
    # program from pushing characters into a shared terminal (TIOCSTI).
    args += ["--new-session"]
    args += ["--uid", "1000", "--gid", "1000", "--hostname", "box", "--cap-drop", "ALL"]
    args += ["--ro-bind", "/usr", "/usr"]
    for top in _SYSTEM:
        if os.path.islink(top):
            args += ["--symlink", os.readlink(top), top]
        elif os.path.isdir(top):
            args += ["--ro-bind", top, top]
    for path in _ETC:
        args += ["--ro-bind-try", path, path]
    # Nothing there is for writing. If root started cheeseless, a box could else change settings of
    # the whole machine in /proc/sys: one of them names a program that the kernel runs as root.
    args += ["--proc", "/proc", "--remount-ro", "/proc", "--dev", "/dev", "--dir", HOME]
    if os.path.exists("/proc/keys"):  # names the keys of the operator's session
        args += ["--ro-bind", "/dev/null", "/proc/keys"]
    args += ["--size", _TMP_BYTES, "--tmpfs", "/tmp"]  # noqa: S108 - the box's own tmpfs
    for mount in box.mounts:
        source = str(mount.source)
        if mount.mode == "scratch":
            args += ["--overlay-src", source, "--tmp-overlay", mount.target]
        else:
            args += ["--bind" if mount.mode == "rw" else "--ro-bind", source, mount.target]
    env = {"HOME": HOME, "TMPDIR": "/tmp", "LANG": "C.UTF-8", "TERM": "dumb"}  # noqa: S108
    for name, value in {**env, **box.env, "PATH": ":".join((*box.path, BASE_PATH))}.items():
        args += ["--setenv", name, value]
    return [*args, "--chdir", box.cwd]


def _memory(data: bytes) -> int:
    """A file that is only a descriptor, so there is nothing to clean up."""
    fd = os.memfd_create("cheeseless")
    os.write(fd, data)
    os.lseek(fd, 0, os.SEEK_SET)
    return fd


def _reset_devices() -> None:
    """Undo what an earlier box did to the devices that all of them share with this machine.

    Their times are open to everybody, and root's boxes own them, so a box could leave a message
    there for the next one. bubblewrap can only make them read-only together with unusable.
    """
    for path in _DEVICES:
        with suppress(OSError):  # what we may not change, no box of ours could
            os.utime(path)
            os.chmod(path, 0o666)  # noqa: S103 - as on every Linux


def _filter() -> bytes:
    machine = platform.machine()
    try:
        return seccomp.program(machine)
    except KeyError:
        known = ", ".join(seccomp.MACHINES)
        raise SandboxError(f"boxes are not ready for {machine} processors, only {known}") from None


class Process:
    """A started box. Leaving the ``with`` block ends whatever is still running in it.

    The box also dies with the thread that started it, so start it where you wait for it.
    ``scratch`` mounts need :func:`run`.
    """

    def __init__(
        self,
        box: Box,
        command: Sequence[str],
        *,
        stderr: IO[bytes] | int = subprocess.PIPE,
    ) -> None:
        self._command = command[0]
        self._report: dict[bytes, bytes] | None = None
        bwrap, calls = find_bwrap(), _filter()
        # What crashes in a box may have keys or hidden inputs in its memory, and /work is where a
        # core dump would go: into the project.
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        self._status, status = os.pipe()
        handed = [status]
        try:
            handed.append(_memory(calls))
            args = ["--json-status-fd", str(status), "--seccomp", str(handed[-1])]
            for path, text in _FILES.items():
                handed.append(_memory(text.encode()))
                args += ["--file", str(handed[-1]), path]
            args += _options(box)
            if any("\0" in arg for arg in args):  # it would smuggle in options of its own
                raise ValueError("a path or an environment variable contains a NUL byte")
            handed.append(_memory(os.fsencode("".join(f"{arg}\0" for arg in args))))
            _reset_devices()
            # The box's environment travels with the options. In bubblewrap's own environment
            # an LD_PRELOAD from the contract would run code outside the box, and in its
            # arguments every user of this machine could read an agent's key.
            self.popen = subprocess.Popen(
                [bwrap, "--args", str(handed[-1]), "--", *command],
                env={},
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=stderr,
                pass_fds=(*handed, *box.fds),
                start_new_session=True,
            )
        except (OSError, ValueError) as exc:
            os.close(self._status)
            if isinstance(exc, ValueError):
                raise NotStarted(f"{self._command}: {exc}") from exc
            if exc.errno == errno.E2BIG:
                raise NotStarted(f"{self._command}: {exc.strerror}") from exc
            raise SandboxError(f"cannot start bubblewrap: {exc}") from exc
        finally:
            for fd in handed:
                os.close(fd)

    def __enter__(self) -> Process:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.kill()
        for stream in (self.popen.stdin, self.popen.stdout, self.popen.stderr):
            if stream is not None:
                with suppress(BrokenPipeError):  # input nobody will read any more
                    stream.close()

    def kill(self) -> None:
        """End the box. Returns when its last process is gone and can no longer write anywhere.

        The whole process group is killed, because a box that is still being set up does not
        notice the death of its parent. With ``--new-session`` the box runs in a session of its
        own, out of that group, so the first process of its PID namespace is also signalled by
        itself: when the kernel lets that one go, it takes the rest of the namespace with it.
        """
        if self._report is not None:
            return
        if self.popen.poll() is None:
            os.killpg(self.popen.pid, signal.SIGKILL)
        self.popen.wait()
        with os.fdopen(self._status, "rb") as status:  # JSON, but killed in mid-word perhaps
            self._report = dict(re.findall(rb'"(child-pid|exit-code)": (\d+)', status.read()))
        with suppress(KeyError, OSError):  # there is no first process, or it is gone already
            first = os.pidfd_open(int(self._report[b"child-pid"]))
            with suppress(OSError):  # it may have ended between the report and here
                signal.pidfd_send_signal(first, signal.SIGKILL)
            poll = select.poll()
            poll.register(first, select.POLLIN)
            poll.poll(_LAST_BREATH_MS)
            os.close(first)

    def finish(self, out: bytes = b"", err: bytes = b"") -> Done:
        """The result of a command that has ended. Raises if it never got to run.

        ``err`` is what the box printed: that is where bubblewrap explains itself.
        """
        self.kill()
        assert self._report is not None  # noqa: S101 - set by kill
        if b"exit-code" in self._report:  # written only when the command really started
            return Done(int(self._report[b"exit-code"]), out, err)
        message = err.decode(errors="replace").strip()
        _, failed, reason = message.partition(f"bwrap: execvp {self._command}: ")
        if failed:
            reason = reason.replace("No such file or directory", "command not found")
            raise NotStarted(f"{self._command}: {reason}")
        # Only its own words: a program that was running may have repeated a hidden input.
        own = "\n".join(line for line in message.splitlines() if line.startswith("bwrap: "))
        code = self.popen.returncode
        raise SandboxError(own or f"bubblewrap ended with status {code} and no explanation")


@cache
def has_overlay() -> bool:
    """Can this bubblewrap and kernel mount a throwaway overlay? Asked by trying.

    Replacing a directory is the hard part: older kernels mount an overlay that cannot do it.
    """
    with tempfile.TemporaryDirectory(prefix="cheeseless-") as tmp:
        (Path(tmp) / "probe").mkdir()
        box = Box((Mount(Path(tmp), WORK, "scratch"),))
        try:
            replace_it = ["/bin/sh", "-c", "rmdir probe && mkdir probe"]
            return _run(box, replace_it, b"", 20, OUTPUT_LIMIT).code == 0
        except SandboxError:
            return False


@contextmanager
def _materialised(box: Box) -> Iterator[Box]:
    """Without overlays a scratch mount is a real copy: slower, and the same to see.

    One difference is the kernel's: an overlay refuses (EXDEV) to rename a directory that came
    with the mount. The copy is made next to the original, where some filesystems do it for
    free, and where it is found and removed with the rest if this process is killed.
    """
    if has_overlay():
        yield box
        return
    with ExitStack() as cleanup:
        mounts = []
        for mount in box.mounts:
            if mount.mode == "scratch":
                place = cleanup.enter_context(scratch(mount.source.parent, ".copy-"))
                copy = place / "files"
                argv = ["cp", "-a", "--reflink=auto", str(mount.source), str(copy)]
                done = subprocess.run(argv, capture_output=True)
                if done.returncode != 0:
                    reason = done.stderr.decode(errors="replace").strip()[-1000:]
                    raise SandboxError(f"cannot copy {mount.source}: {reason}")
                mount = Mount(copy, mount.target, "rw")
            mounts.append(mount)
        yield replace(box, mounts=tuple(mounts))


def run(
    box: Box,
    command: Sequence[str],
    *,
    stdin: bytes = b"",
    timeout: float,
    limit: int = OUTPUT_LIMIT,
) -> Done:
    """Run ``command`` in ``box`` and wait, the way a shell does.

    A command that cannot be started is an exit code, not an exception. One that runs for more
    than ``timeout`` seconds, or prints more than ``limit`` bytes, is stopped.
    """
    began = time.monotonic()
    try:
        with _materialised(box) as ready:
            begun = time.monotonic()
            done = _run(ready, command, stdin, timeout, limit)
            ran = time.monotonic() - begun
        return replace(done, copying=time.monotonic() - began - ran)
    except NotStarted as exc:
        return Done(NOT_FOUND, b"", f"{exc}\n".encode(errors="replace"))
    except OSError as exc:
        raise SandboxError(f"cannot run a box: {exc}") from exc


def _run(box: Box, command: Sequence[str], stdin: bytes, timeout: float, limit: int) -> Done:
    """Feed stdin and drain both outputs under one deadline."""
    deadline = time.monotonic() + timeout
    with Process(box, command) as process, selectors.DefaultSelector() as selector:
        source, out, err = process.popen.stdin, process.popen.stdout, process.popen.stderr
        assert source and out and err  # noqa: S101 - always piped here
        kept = {out: bytearray(), err: bytearray()}
        pending = memoryview(stdin)
        os.set_blocking(source.fileno(), False)
        selector.register(source, selectors.EVENT_WRITE)
        for stream in kept:
            selector.register(stream, selectors.EVENT_READ, kept[stream])
        while selector.get_map():
            left = deadline - time.monotonic()
            late, flooded = left <= 0, any(len(data) > limit for data in kept.values())
            if late or flooded:
                process.kill()
                code = process.popen.returncode
                return Done(code, bytes(kept[out]), bytes(kept[err]), late, flooded)
            for key, _mask in selector.select(left):
                if key.fileobj is source:
                    try:
                        pending = pending[os.write(key.fd, pending[:65536]) :]
                    except BrokenPipeError:  # it ended, or closed its input, without reading it
                        pending = pending[:0]
                    if not pending:
                        selector.unregister(source)
                        source.close()
                elif data := os.read(key.fd, 65536):
                    key.data.extend(data)
                else:
                    selector.unregister(key.fileobj)
        return process.finish(bytes(kept[out]), bytes(kept[err]))
