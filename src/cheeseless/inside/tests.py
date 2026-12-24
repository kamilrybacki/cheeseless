"""Runs inside a box: collect and run the acceptance tests, and report each outcome.

The tests see this box: the acceptance files, pytest and nothing else. The program under test
is not here. ``candidate.run(...)`` asks the host over an inherited socket, and the host starts
the program in a box of its own, so neither side can read or touch the other.

The conversation is JSON lines. The host answers a call with a result and nothing else:

- ``{"started": true}``: this box works; what goes wrong from now on is the doing of the tests
- ``{"hints": [test, texts]}``: all that a coder may hear from this test, said before any test runs
- ``{"test": [id, criteria, hint, outcome, message]}``: what is known about a test, sent on every
  change, so that a run which is cut short still tells how far it got. The hint is the one of its
  texts that applies as things are now
- ``{"call": [test, args, stdin, timeout]}``: start the program
- ``{"end": [pytest's exit status, errors]}``: the last thing said
"""

from __future__ import annotations

import base64
import json
import os
import socket
import sys
import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import suppress
from dataclasses import dataclass
from typing import Any

import pytest

MESSAGE_LIMIT = 4000
OPTIONS = (  # for the real run and for a trial alike, both started where the tests are
    *("-c", os.devnull, "--rootdir=.", "--confcutdir=.", "--import-mode=importlib"),
    *("--strict-markers", "-p", "no:cacheprovider"),
    # Enough of a difference to understand it. All of it can take pytest minutes to work out.
    *("-o", "truncation_limit_lines=60", "-o", "truncation_limit_chars=3000"),
)


class Host:
    """The other end of the socket. One question at a time, whatever the tests' threads do."""

    def __init__(self, fd: int) -> None:
        self._stream = socket.socket(fileno=fd).makefile("rwb")
        self._lock = threading.Lock()

    def send(self, message: dict[str, Any], *, reply: bool = False) -> dict[str, Any]:
        with self._lock:
            self._stream.write(json.dumps(message).encode() + b"\n")
            self._stream.flush()
            answer = self._stream.readline() if reply else b"{}"
        if not answer:
            os._exit(3)  # the host gave up on this run; there is nobody left to report to
        return dict(json.loads(answer))


@dataclass(frozen=True)
class Result:
    returncode: int
    stdout: str
    stderr: str
    stopped: str = ""  # why the program had to be stopped, if it had to be


class Candidate:
    """The program under test, started once per call with the contract's ``run`` command.

    Every call starts from a fresh copy of the project: nothing a call writes is there for the
    next one.
    """

    def __init__(self, host: Host, test: str) -> None:
        self._host = host
        self._test = test
        self.last: Result | None = None

    def run(
        self,
        args: Sequence[str] = (),
        stdin: str | bytes | None = None,
        timeout: float | None = None,
    ) -> Result:
        if isinstance(args, str):
            raise TypeError("args must be a list of strings, such as ['--help']")
        data = stdin.encode() if isinstance(stdin, str) else stdin or b""
        words = [os.fsdecode(a) if isinstance(a, bytes) else str(a) for a in args]
        call = [self._test, words, base64.b64encode(data).decode(), timeout]
        answer = self._host.send({"call": call}, reply=True)
        out, err = (base64.b64decode(answer[k]).decode(errors="replace") for k in ("out", "err"))
        self.last = Result(answer["code"], out, err, answer["stopped"])
        if self.last.stopped:
            pytest.fail(f"the program {self.last.stopped}", pytrace=False)
        return self.last


When = Callable[[Result], object]


def _claim(id: object, hint: object = None) -> tuple[str, str]:  # noqa: A002 - as documented
    return str(id), str(hint or "")


def _tell(text: object, *, when: When | None = None) -> tuple[str, When | None]:
    if not isinstance(text, str) or not text.strip():
        raise TypeError
    return text, when


def _as_written(item: pytest.Item, name: str) -> Iterator[pytest.Mark]:
    """The marks of a test from top to bottom: those of its case, function, class and module."""
    case = getattr(item, "callspec", None)
    first = list(case.marks) if case else []
    yield from (mark for mark in first if mark.name == name)
    for node in reversed(item.listchain()):
        own = [m for m in node.own_markers if m.name == name and not any(m is c for c in first)]
        # pytest has decorators from the bottom up, and the list that a module has as it is.
        yield from own if isinstance(node, pytest.Module) else reversed(own)


class Test:
    """What is known about one test."""

    def __init__(self, item: pytest.Item) -> None:
        self.id = item.nodeid
        self.outcome = "not run"
        self.message = "the run ended before this test started"
        self.candidate: Candidate | None = None
        self.errors: list[str] = []
        claims = []
        for mark in item.iter_markers("criterion"):
            with suppress(TypeError):  # it names no criterion, and the host will say so
                claims.append(_claim(*mark.args, **mark.kwargs))
        self.criteria = list(dict.fromkeys(criterion for criterion, _hint in claims))
        # What the coder may hear, and when. The hint is the last word.
        self.texts: list[tuple[str, When | None]] = []
        for mark in _as_written(item, "tell"):
            try:
                self.texts.append(_tell(*mark.args, **mark.kwargs))
            except TypeError:
                usage = '@pytest.mark.tell("...", when=lambda result: ...)'
                self.errors.append(
                    f"{self.id}: a tell mark needs a text, and may have when: {usage}"
                )
        self.texts += [(hint, None) for _criterion, hint in claims if hint][:1]
        self.hint, _broken = self.hear()

    def hear(self) -> tuple[str, list[str]]:
        """The first text that applies now, or "". With it the conditions that broke on the way."""
        last = self.candidate.last if self.candidate else None
        broken: list[str] = []
        for text, when in self.texts:
            if when is None:
                return text, broken
            try:
                if last is not None and when(last):
                    return text, broken
            except BaseException as exc:  # what pytest.skip() raises is no Exception
                broken.append(f"{text!r} was passed over: its when= raised {exc!r}")
        return "", broken

    def note(self, report: pytest.TestReport) -> None:
        """Take in the report on its setup, on the test itself or on its teardown."""
        if self.outcome == "failed":
            return  # the first failure is the one that explains the others
        crash = getattr(report.longrepr, "reprcrash", None)
        text = crash.message if crash is not None else str(report.longrepr or "")
        if report.failed:
            self.outcome, self.message = "failed", text[:MESSAGE_LIMIT]
            self.hint, broken = self.hear()
            heard = self.hint or f"only that {' and '.join(self.criteria) or 'something'} fails"
            # For whoever tries the tests. Nobody reads what pytest prints in the real run.
            report.sections.append(("the coder hears", "\n".join([heard, *broken])))
        elif report.skipped or hasattr(report, "wasxfail"):
            # Skip, xfail and xpass all hide what really happens.
            self.outcome, self.message = "skipped", text[:MESSAGE_LIMIT]
        elif report.when == "call" and self.outcome == "not run":
            self.outcome, self.message = "passed", ""


class Recorder:
    """The plugin that gives the tests their ``candidate`` and tells the host how they do."""

    def __init__(self, host: Host) -> None:
        self._host = host
        self.tests: dict[str, Test] = {}
        self.errors: list[str] = []

    def _tell(self, test: Test) -> None:
        facts = [test.id, test.criteria, test.hint, test.outcome, test.message]
        self._host.send({"test": facts})

    def pytest_configure(self, config: pytest.Config) -> None:
        config.addinivalue_line("markers", "criterion(id, hint=None): what this test proves")
        about = "tell(text, when=None): what the coder hears when this test fails"
        config.addinivalue_line("markers", about)

    @pytest.fixture
    def candidate(self, request: pytest.FixtureRequest) -> Candidate:
        made = Candidate(self._host, request.node.nodeid)
        self.tests[request.node.nodeid].candidate = made
        return made

    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(self, items: list[pytest.Item]) -> None:
        self.tests = {item.nodeid: Test(item) for item in items}
        for test in self.tests.values():
            self.errors += test.errors
            self._host.send({"hints": [test.id, [text for text, _when in test.texts]]})
            self._tell(test)
        # The host now knows every test there is. A result for any other id, or a second such
        # announcement, is something test code made up: the host turns it into an error.
        self._host.send({"collected": sorted(self.tests)})

    def pytest_collectreport(self, report: pytest.CollectReport) -> None:
        if not report.passed:  # a file that skips itself hides its tests just as well
            self.errors.append(f"{report.nodeid}: {str(report.longrepr)[-MESSAGE_LIMIT:]}")

    def pytest_runtest_logstart(self, nodeid: str) -> None:
        self.tests[nodeid].message = "the run ended while this test was running"
        self._tell(self.tests[nodeid])

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        self.tests[report.nodeid].note(report)

    def pytest_runtest_logfinish(self, nodeid: str) -> None:
        self._tell(self.tests[nodeid])


def main() -> None:
    *parts, fd = sys.argv[1:]
    host = Host(int(fd))
    host.send({"started": True})
    # Helpers next to the tests come after Python's own modules, as in a trial: one that is called
    # random.py would else be in the way of pytest, and look like a fault of this machine.
    sys.path += [os.path.abspath(part) for part in parts]
    recorder = Recorder(host)
    code = pytest.main([*OPTIONS, "-q", "--no-summary", *parts], plugins=[recorder])
    host.send({"end": [int(code), recorder.errors]})


if __name__ == "__main__":
    main()
