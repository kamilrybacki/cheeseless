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
        if exposes_tasks(Path(entry)):
            raise ConfigError(
                f"[sandbox] mounts: {entry} would show every box the hidden tests; "
                "mount the tool's own directory instead"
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
            raise SandboxError(
                f"{name}: command not found in a box. A tool has to be added to [sandbox] in "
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
) -> Report:
    """Run the tests in ``acceptance`` against ``project``, or against ``program`` instead.

    The tests are not trusted to behave: whatever they do, the outcome is a report.
    """
    began = time.monotonic()
    start = tuple(program or contract.run)
    box = _program_box(contract, settings, Mount(project, WORK, "scratch"), [start])
    for mount in box.mounts:
        if acceptance.resolve().is_relative_to(mount.source.resolve()):
            raise SandboxError(f"{mount.source} contains the tests: the program must not see it")
    suite = _Suite(box, start, began + timeout, call_timeout)
    ours, theirs = socket.socketpair()
    with ours, theirs:
        tests, command = _test_box(acceptance, theirs.fileno())
        with Process(tests, command, stderr=subprocess.STDOUT) as process:
            theirs.close()
            trouble = suite.follow(process, ours)
    printed = suite.printed.decode(errors="replace").strip()
    if not suite.started:
        raise SandboxError(f"the tests could not be started: {printed or 'no sign of life'}")
    errors = (*suite.errors, *([f"{trouble}\n{printed}".strip()] if trouble else []))
    results = (replace(t, calls=tuple(suite.calls[name])) for name, t in suite.tests.items())
    return Report(tuple(results), errors, suite.timed_out, time.monotonic() - began)


def bare_start(
    contract: Contract, project: Path, settings: SandboxConfig, *, timeout: float
) -> Call:
    """One start of the program without arguments or input, seen the way a test sees it."""
    box = _program_box(contract, settings, Mount(project, WORK, "scratch"), [contract.run])
    done = run(box, contract.run, timeout=timeout)
    return Call((), "", done.code, _text(done.out), _text(done.err), done.timed_out)


def _test_box(acceptance: Path, fd: int) -> tuple[Box, list[str]]:
    """Where the tests run, and how: with Python, pytest, the acceptance files and a line to us."""
    python, mounts = interpreter()
    spec = importlib.util.find_spec("pytest")
    if spec is None or spec.origin is None:
        raise SandboxError("cheeseless is installed without pytest: install it again")
    library = Path(spec.origin).parent.parent
    mounts += (Mount(Path(__file__).parent / "inside", INSIDE), Mount(acceptance, _TESTS))
    if not library.is_relative_to("/usr"):
        mounts += (Mount(library, str(library)),)
    parts = [name for name in ("hidden", "contract") if (acceptance / name).is_dir()]
    # The tests may import helpers that lie next to them, as they could under plain pytest.
    path = ":".join([str(library), *(f"{_TESTS}/{name}" for name in parts)])
    env = {"PYTHONPATH": path, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"}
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
    parts = ("contract.py", "results.py", "inside/tests.py", "inside/trial.py")
    needed = [ours / name for name in parts]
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
        self, box: Box, start: tuple[str, ...], deadline: float, call_timeout: float
    ) -> None:
        self._box, self._start = box, start
        self._deadline, self._call_timeout = deadline, call_timeout
        self._latest = 2 * deadline - time.monotonic()
        self._status: int | None = None  # how pytest ended, once it has
        self.started = False  # as long as it is false, the box is at fault and not the tests
        self.timed_out = False
        self.tests: dict[str, TestResult] = {}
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
            case {"test": [str(name), list(claims), str(hint), str(outcome), str(text)]} if (
                outcome in _OUTCOMES and len(self.tests) <= _TESTS_LIMIT
            ):
                criteria = tuple(map(_text, claims))
                result = TestResult(_text(name), criteria, outcome, _text(hint), _text(text))
                self.tests[name] = result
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
        self.calls[test].append(Call(given, _text(stdin), done.code, *printed, done.timed_out))
        out, err = (base64.b64encode(data).decode() for data in (done.out, done.err))
        return {"stopped": _stopped(done, limit), "code": done.code, "out": out, "err": err}
