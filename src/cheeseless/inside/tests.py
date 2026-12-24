"""Runs inside a box: collect and run the acceptance tests, and report each outcome.

The tests see this box: the acceptance files, pytest and nothing else. The program under test
is not here. ``candidate.run(...)`` asks the host over an inherited socket, and the host starts
the program in a box of its own, so neither side can read or touch the other.

The conversation is JSON lines. The host answers a call with a result and nothing else:

- ``{"started": true}``: this box works; what goes wrong from now on is the doing of the tests
- ``{"test": [id, criteria, hint, outcome, message]}``: what is known about a test, sent on every
  change, so that a run which is cut short still tells how far it got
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
from collections.abc import Sequence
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


class Candidate:
    """The program under test, started once per call with the contract's ``run`` command.

    Every call starts from a fresh copy of the project: nothing a call writes is there for the
    next one.
    """

    def __init__(self, host: Host, test: str) -> None:
        self._host = host
        self._test = test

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
        if answer["stopped"]:
            pytest.fail(f"the program {answer['stopped']}", pytrace=False)
        out, err = (base64.b64decode(answer[k]).decode(errors="replace") for k in ("out", "err"))
        return Result(answer["code"], out, err)


def _claim(id: object, hint: object = None) -> tuple[str, str]:  # noqa: A002 - as documented
    return str(id), str(hint or "")


class Test:
    """What is known about one test."""

    def __init__(self, item: pytest.Item) -> None:
        self.id = item.nodeid
        self.outcome = "not run"
        self.message = "the run ended before this test started"
        claims = []
        for mark in item.iter_markers("criterion"):
            with suppress(TypeError):  # it names no criterion, and the host will say so
                claims.append(_claim(*mark.args, **mark.kwargs))
        self.criteria = list(dict.fromkeys(criterion for criterion, _hint in claims))
        self.hint = next((hint for _criterion, hint in claims if hint), "")

    def note(self, report: pytest.TestReport) -> None:
        """Take in the report on its setup, on the test itself or on its teardown."""
        if self.outcome == "failed":
            return  # the first failure is the one that explains the others
        crash = getattr(report.longrepr, "reprcrash", None)
        text = crash.message if crash is not None else str(report.longrepr or "")
        if report.failed:
            self.outcome, self.message = "failed", text[:MESSAGE_LIMIT]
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

    @pytest.fixture
    def candidate(self, request: pytest.FixtureRequest) -> Candidate:
        return Candidate(self._host, request.node.nodeid)

    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(self, items: list[pytest.Item]) -> None:
        self.tests = {item.nodeid: Test(item) for item in items}
        for test in self.tests.values():
            self._tell(test)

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
    recorder = Recorder(host)
    code = pytest.main([*OPTIONS, "-q", "--no-summary", *parts], plugins=[recorder])
    host.send({"end": [int(code), recorder.errors]})


if __name__ == "__main__":
    main()
