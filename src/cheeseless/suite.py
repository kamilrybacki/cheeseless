"""Build a program, and run the acceptance tests against it.

The tests run in one box and every start of the program in another. This module sits between
them: it takes arguments and input from the tests and brings back what the program printed (the
other half is ``inside/tests.py``). So the tests cannot reach the program's files, and the
program cannot reach the tests.

Whatever goes wrong with this machine is raised as :class:`SandboxError`. Only what the program
or the tests did becomes a result.
"""

from __future__ import annotations

import base64
import importlib.util
import json
import os
import re
import selectors
import shlex
import socket
import subprocess
import time
from collections import defaultdict, deque
from collections.abc import Iterator, Sequence
from contextlib import nullcontext, suppress
from dataclasses import dataclass, replace
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path
from typing import IO

from cheeseless.config import ConfigError, SandboxConfig, user_file
from cheeseless.contract import Contract
from cheeseless.egress import open_egress
from cheeseless.project import exposes_tasks
from cheeseless.results import Call, Report, TestResult
from cheeseless.sandbox import (
    INSIDE,
    OUTPUT_LIMIT,
    WORK,
    Box,
    Done,
    Mount,
    Process,
    SandboxError,
    interpreter,
    run,
)

_TESTS = "/tests"
_OUTCOMES = ("passed", "failed", "skipped", "not run")
_STUCK = ("failed", "skipped")  # a non-pass that a later message may not turn back into a pass
_TEXT_LIMIT = 4000  # characters kept of each text that is stored with a result
_CALLS_LIMIT = 50  # calls kept per test: the last ones
_TESTS_LIMIT = 10_000
_MESSAGE_LIMIT = 64 * 1024 * 1024  # what the tests may say at once, input for the program included
_GRACE = 5  # seconds for the box of silent tests to end, before we conclude that it will not


@dataclass(frozen=True, slots=True)
class Built:
    ok: bool
    log: str = ""  # the failing step and the tail of its output


def toolchain(settings: SandboxConfig) -> tuple[tuple[Mount, ...], tuple[str, ...], dict[str, str]]:
    """The operator's own tools (mounts, PATH, environment), at the paths they have here."""
    for entry in settings.mounts:
        if exposes_tasks(Path(entry), settings.tested):
            raise ConfigError(
                f"[sandbox] mounts: {entry} would show every box the hidden tests, or those of "
                "earlier tasks in this repository; mount the tool's own directory instead"
            )
    mounts = (Path(entry).expanduser() for entry in settings.mounts)
    path = (str(Path(entry).expanduser()) for entry in settings.path)
    env = {name: str(value) for name, value in settings.env.items()}
    return tuple(Mount(m, str(m)) for m in mounts), tuple(path), env


def tools(contract: Contract, settings: SandboxConfig, commands: Sequence[Sequence[str]]) -> Box:
    """A box for ``commands`` of the contract, once it is certain that their tools are in it.

    A tool that is missing here is no fault of the program, and no program can fix it (unless
    the operator put directories of the project on PATH).
    """
    mounts, path, env = toolchain(settings)
    box = Box(mounts, {**env, **contract.env}, path, cwd="/")
    names = {command[0] for command in commands if "/" not in command[0]}
    for name in () if any(entry.startswith(WORK) for entry in path) else sorted(names):
        if run(box, ["/bin/sh", "-c", 'command -v "$1"', "sh", name], timeout=60).code != 0:
            shown = name if re.fullmatch(r"[\w.+-]{1,60}", name) else repr(name[:60])
            raise SandboxError(
                f"{shown}: command not found in a box. A tool has to be added to [sandbox] in "
                f"{user_file()} (mounts and path); a program has to be started by its path"
            )
    return box


def _program_box(
    contract: Contract, settings: SandboxConfig, project: Mount, commands: Sequence[Sequence[str]]
) -> Box:
    box = tools(contract, settings, commands)
    return replace(box, mounts=(*box.mounts, project), cwd=WORK)


def _text(value: object) -> str:
    """The head and the tail of ``value``, in characters that can be stored."""
    data = value if isinstance(value, bytes) else str(value).encode(errors="replace")
    text = data.decode(errors="replace")
    left_out, half = len(text) - _TEXT_LIMIT, _TEXT_LIMIT // 2
    if left_out <= 0:
        return text
    return f"{text[:half]}\n[... {left_out} characters left out ...]\n{text[-half:]}"


def _scramble_table() -> bytes:
    """Each byte to itself, except a letter or digit, which moves on by one within its kind."""
    table = bytearray(range(256))
    for lo, hi in ((ord("a"), ord("z")), (ord("A"), ord("Z")), (ord("0"), ord("9"))):
        for value in range(lo, hi + 1):
            table[value] = lo + (value - lo + 1) % (hi - lo + 1)
    return bytes(table)


_SCRAMBLE = _scramble_table()


def _scrambled(data: bytes) -> bytes:
    """``data`` with every letter and digit changed, its length and layout kept."""
    return data.translate(_SCRAMBLE)


def _stopped(done: Done, limit: float) -> str:
    """Why it did not come to an end by itself, or ""."""
    if done.timed_out:
        return f"was still running after {limit:g} s"
    return f"printed more than {OUTPUT_LIMIT // 1024**2} MiB" if done.flooded else ""


def build(contract: Contract, project: Path, settings: SandboxConfig, *, timeout: float) -> Built:
    """Run the contract's build steps in ``project``, which then holds the finished program.

    Each step gets a box of its own: only what it leaves in ``project`` is there for the next.
    """
    deadline = time.monotonic() + timeout
    box = _program_box(contract, settings, Mount(project, WORK, "rw"), contract.build)
    online = contract.build and settings.build_hosts
    with open_egress(settings.build_hosts) if online else nullcontext() as egress:
        for step in contract.build:
            ready, command = (egress.attach(box), egress.wrap(step)) if egress else (box, step)
            done = run(ready, command, timeout=deadline - time.monotonic())
            end = _stopped(done, timeout) or (done.code and f"ended with exit code {done.code}")
            if end:
                refused = sorted(egress.refused) if egress else []
                blocked = f"\nIt has no access to {', '.join(refused)}." if refused else ""
                printed = f"{_text(done.out)}{_text(done.err)}".strip()
                return Built(False, f"$ {shlex.join(step)}\n{printed}\nIt {end}.{blocked}")
    return Built(True)


def run_suite(
    contract: Contract,
    acceptance: Path,
    project: Path,
    settings: SandboxConfig,
    *,
    timeout: float,
    call_timeout: float,
    program: Sequence[str] | None = None,
    scramble: bool = False,
) -> Report:
    """Run the tests in ``acceptance`` against ``project``, or against ``program`` instead.

    The tests are not trusted to behave: whatever they do, the outcome is a report. With
    ``scramble`` the program runs as it is, but every letter and digit of what it prints is
    changed before a test sees it, so a test that passes anyway does not look at what is printed.
    """
    began = time.monotonic()
    start = tuple(program or contract.run)
    box = _program_box(contract, settings, Mount(project, WORK, "scratch"), [start])
    for mount in box.mounts:
        if acceptance.resolve().is_relative_to(mount.source.resolve()):
            raise SandboxError(f"{mount.source} contains the tests: the program must not see it")
    suite = _Suite(box, start, began + timeout, call_timeout, scramble=scramble)
    ours, theirs = socket.socketpair()
    with ours, theirs:
        tests, command = _test_box(contract, acceptance, settings, theirs.fileno())
        with Process(tests, command, stderr=subprocess.STDOUT) as process:
            theirs.close()
            trouble = suite.follow(process, ours)
    printed = suite.printed.decode(errors="replace").strip()
    if not suite.started:
        raise SandboxError(f"the tests could not be started: {printed or 'no sign of life'}")
    errors = (*suite.errors, *([f"{trouble}\n{printed}".strip()] if trouble else []))
    results = [replace(t, calls=tuple(suite.calls[name])) for name, t in suite.tests.items()]
    if contract.tests:  # none of these is public, whatever its name says
        results = [replace(t, id=f"./{t.id}") if t.public else t for t in results]
    known = suite.owned | suite.tests.keys()
    others = [call for name, calls in suite.calls.items() if name not in known for call in calls]
    return Report(
        tuple(results),
        errors,
        suite.timed_out,
        time.monotonic() - began,
        suite.hints,
        tuple(others[-_CALLS_LIMIT:]),
    )


def bare_start(
    contract: Contract, project: Path, settings: SandboxConfig, *, timeout: float
) -> Call:
    """One start of the program without arguments or input, seen the way a test sees it."""
    box = _program_box(contract, settings, Mount(project, WORK, "scratch"), [contract.run])
    done = run(box, contract.run, timeout=timeout)
    return Call((), "", done.code, _text(done.out), _text(done.err), done.timed_out)


def _test_box(
    contract: Contract, acceptance: Path, settings: SandboxConfig, fd: int
) -> tuple[Box, list[str]]:
    """Where the tests run, and how: with Python, the acceptance files and a line to us, and then
    either with pytest or with the contract's own command and the operator's tools."""
    python, mounts = interpreter()
    if contract.tests:
        mounts += (Mount(Path(__file__).parent / "inside", INSIDE), Mount(acceptance, _TESTS))
        box, (_mounts, _path, env) = (
            tools(contract, settings, [contract.tests]),
            toolchain(settings),
        )
        ready = replace(box, mounts=(*box.mounts, *mounts), env=env, cwd=_TESTS, fds=(fd,))
        given = [str(fd), ",".join(contract.ids), *contract.tests]
        return ready, [python, "-ISu", f"{INSIDE}/command.py", *given]
    spec = importlib.util.find_spec("pytest")
    if spec is None or spec.origin is None:
        raise SandboxError("cheeseless is installed without pytest: install it again")
    library = Path(spec.origin).parent.parent
    mounts += (Mount(Path(__file__).parent / "inside", INSIDE), Mount(acceptance, _TESTS))
    if not library.is_relative_to("/usr"):
        mounts += (Mount(library, str(library)),)
    parts = [name for name in ("hidden", "contract") if (acceptance / name).is_dir()]
    env = {"PYTHONPATH": str(library), "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}
    command = [python, "-PsSu", f"{INSIDE}/tests.py", *parts, str(fd)]
    return Box(mounts, env, cwd=_TESTS, fds=(fd,)), command


def trial(script: Path) -> tuple[Mount, ...]:
    """What a box needs so that whoever works there can try the tests: ``/cheeseless/try-tests``.

    The command is written to ``script``. It runs ``inside/trial.py`` with our Python, because
    the box may have none. Of cheeseless and its libraries only what that needs is mounted.
    """
    python, mounts = interpreter()
    ours = Path(__file__).parent
    roots = {str(ours.parent)}
    inside = ("tests.py", "trial.py", "command.py", "candidate.py")
    needed = [ours / name for name in ("contract.py", "results.py")]
    needed += [ours / "inside" / name for name in inside]
    names = ["pytest", "pyyaml"]
    for name in names:  # which grows: what these need is needed as well
        with suppress(PackageNotFoundError):  # it is for other systems only
            found = distribution(name)
            root = Path(str(found.locate_file("")))
            roots.add(str(root))
            tops = {file.parts[0] for file in found.files or ()} - {"..", "__pycache__"}
            needed += [root / top for top in sorted(tops) if (root / top).exists()]
            wants = (want for want in found.requires or () if "extra ==" not in want)
            names += {re.split(r"[^\w.-]", want)[0] for want in wants} - set(names)
    code = f"import sys; sys.path += {sorted(roots)}; import cheeseless.inside.trial as t; t.main()"
    text = (
        "#!/bin/sh\nexport PYTEST_DISABLE_PLUGIN_AUTOLOAD=1\n"
        f'exec {shlex.quote(python)} -ISBc {shlex.quote(code)} "$@"\n'
    )
    script.write_bytes(os.fsencode(text))
    script.chmod(0o755)
    mounts += tuple(Mount(p, str(p)) for p in needed if not p.is_relative_to("/usr"))
    return (*mounts, Mount(script, f"{INSIDE}/try-tests"))


class _Suite:
    """One run of the tests: the program they talk about, and everything they said so far."""

    def __init__(
        self,
        box: Box,
        start: tuple[str, ...],
        deadline: float,
        call_timeout: float,
        *,
        scramble: bool = False,
    ) -> None:
        self._box, self._start = box, start
        self._scramble = scramble
        self._deadline, self._call_timeout = deadline, call_timeout
        self._latest = 2 * deadline - time.monotonic()
        self._status: int | None = None  # how pytest ended, once it has
        self.started = False  # as long as it is false, the box is at fault and not the tests
        self.timed_out = False
        self.known: set[str] | None = None  # the ids collection announced, once it has
        self.tests: dict[str, TestResult] = {}
        self.hints: dict[str, str] = {}
        self.owned: set[str] = set()  # names of calls that were given to a test afterwards
        self.calls: dict[str, deque[Call]] = defaultdict(lambda: deque(maxlen=_CALLS_LIMIT))
        self.errors: list[str] = []
        self.printed = bytearray()  # the last of it

    def follow(self, process: Process, link: socket.socket) -> str:
        """Listen until the tests are done, end their box, and return what went wrong, if so."""
        output = process.popen.stdout
        assert output  # noqa: S101 - always piped
        trouble, gone = "", False
        try:
            lines = self._lines(link, output)
            while self._status is None:
                self._take(json.loads(next(lines)), link)
            if self._status not in (0, 1, 5) and not self.errors:  # passed, failed, no tests
                trouble = "pytest could not run the tests"
        except TimeoutError:
            self.timed_out = True
        except ConnectionError:
            trouble = "the tests closed their connection to the host"
            with suppress(subprocess.TimeoutExpired):
                process.popen.wait(_GRACE)
                gone = True
        except (ValueError, RecursionError) as exc:
            trouble = f"the tests broke their connection to the host: {exc}"
        process.kill()
        self._hear(output.read())
        if gone:  # the next line raises if this was not the doing of the tests
            code = process.finish(err=bytes(self.printed)).code
            trouble = f"the tests ended early, with exit code {code}"
        return trouble

    def _hear(self, data: bytes) -> None:
        self.printed += data
        del self.printed[:-_TEXT_LIMIT]

    def _left(self) -> float:
        left = self._deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError
        return left

    def _lines(self, link: socket.socket, output: IO[bytes]) -> Iterator[bytearray]:
        """What the tests say. What they print is taken in as well, or they would have to wait."""
        buffer = bytearray()
        with selectors.DefaultSelector() as selector:
            for source in (link, output):
                selector.register(source, selectors.EVENT_READ)
            while True:
                for key, _mask in selector.select(self._left()):
                    data = os.read(key.fd, 65536)
                    if key.fileobj is output:
                        self._hear(data)
                        if not data:
                            selector.unregister(output)
                        continue
                    if not data:
                        raise ConnectionError
                    buffer += data
                    if b"\n" in data:
                        *lines, buffer = buffer.split(b"\n")
                        yield from lines
                    if len(buffer) > _MESSAGE_LIMIT:
                        raise ValueError(f"more than {_MESSAGE_LIMIT // 1024**2} MiB at once")

    def _take(self, message: object, link: socket.socket) -> None:
        """One message. ValueError for anything the tests have no business to say."""
        match message:
            case {"started": True}:
                self.started = True
            case {"collected": list(ids)} if all(isinstance(i, str) for i in ids):
                if self.known is not None:  # test code cannot announce a second collection
                    raise ValueError("the tests announced their collection twice")
                self.known = {_text(i) for i in ids}
            case {"test": [str(name), list(claims), str(hint), str(outcome), str(text)]} if (
                outcome in _OUTCOMES and len(self.tests) <= _TESTS_LIMIT
            ):
                name = _text(name)
                if self.known is not None and name not in self.known:
                    raise ValueError(f"a result for {name}, a test that was never collected")
                old = self.tests.get(name)
                # Outcomes only get worse. Once the host has heard that a test did not pass,
                # nothing the test process says later turns it into a pass; a teardown that fails
                # after the call still counts. So a forged "passed" cannot undo a real failure.
                if old is not None and old.outcome in _STUCK and outcome not in _STUCK:
                    return
                criteria = tuple(map(_text, claims))
                self.tests[name] = TestResult(name, criteria, outcome, _text(hint), _text(text))
            case {"hints": [str(name), list(texts)]} if len(self.hints) <= _TESTS_LIMIT:
                for text in map(_text, texts):
                    self.hints.setdefault(text, _text(name))
            case {"calls": [str(name), list(made)]}:
                for call in map(str, made):
                    self.calls[_text(name)].extend(self.calls.get(call, ()))
                self.owned.update(map(str, made))
            case {"call": [str(name), list(args), str(stdin), int() | float() | None as limit]}:
                answer = self._call(name, list(map(str, args)), base64.b64decode(stdin), limit)
                link.settimeout(self._left())
                link.sendall(json.dumps(answer).encode() + b"\n")
            case {"end": [int(status), list(errors)]}:
                self._status = status
                self.errors += map(_text, errors)
            case _:
                raise ValueError(f"unexpected message {_text(json.dumps(message))}")

    def _call(self, test: str, args: list[str], stdin: bytes, limit: float | None) -> object:
        """Start the program once, and remember what it was given and what it did."""
        if limit is None or not 0 < limit < self._call_timeout:
            limit = self._call_timeout
        left = min(limit, self._left())
        done = run(self._box, [*self._start, *args], stdin=stdin, timeout=left)
        # The tests cannot help it. But there is an end to it.
        self._deadline = min(self._deadline + done.copying, self._latest)
        given, printed = tuple(map(_text, args)), (_text(done.out), _text(done.err))
        # The call keeps what the program really printed; a scrambled run only changes what the
        # test is shown, so that a test which passes on it cannot be looking at the real output.
        self.calls[test].append(Call(given, _text(stdin), done.code, *printed, done.timed_out))
        shown = (
            (_scrambled(done.out), _scrambled(done.err)) if self._scramble else (done.out, done.err)
        )
        out, err = (base64.b64encode(data).decode() for data in shown)
        return {"stopped": _stopped(done, limit), "code": done.code, "out": out, "err": err}
