"""Runs inside a box: tests in any language, started with the contract's ``tests`` command.

The tests start the program with the command ``candidate`` (see ``candidate.py``) and report as TAP
or JUnit XML. This module stands between them and the host. It passes on the calls, one after
another, reads the report when the command has ended, and says what it found in the messages of
``tests.py``. One is added:

- ``{"calls": [test, names]}``: the calls that were made under these names belong to that test

Whatever does not add up is an error and never a pass: a report that is missing, shorter than it was
planned or cannot be read, and a failure that no test accounts for.
"""

from __future__ import annotations

import json
import os
import re
import selectors
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
from bisect import bisect_left
from collections.abc import Callable, Collection, Iterable, Iterator, Sequence
from contextlib import suppress
from dataclasses import dataclass, field, replace
from itertools import groupby
from pathlib import Path
from typing import IO, Any
from xml.etree import ElementTree

MESSAGE_LIMIT = 4000
_OUTPUT_LIMIT = 16 * 1024 * 1024  # of what the tests print, which may be their report
_DEEPEST = 32  # levels of subtests: what is further to the right is no result

Send = Callable[..., dict[str, Any]]


@dataclass(frozen=True)
class Test:
    """One result in the report, and later what it means for us."""

    __test__ = False  # not a pytest class

    name: str
    outcome: str  # "passed", "failed" or "skipped"
    message: str = ""
    end: int = sys.maxsize  # how much was printed when it was complete, if that is known
    criteria: tuple[str, ...] = ()
    hint: str = ""
    calls: tuple[str, ...] = ()


Found = tuple[list[Test], list[str]]  # results, and everything that does not add up


# -- TAP -----------------------------------------------------------------------------------------

_POINT = re.compile(r"(not )?ok\b[ \t]*(\d+)?(?:[ \t]+|$)(?:-(?:[ \t]+|$))?(.*)")
_PLAN = re.compile(r"1\.\.(\d+)[ \t]*(?:#.*)?")
_DIRECTIVE = re.compile(r"(?<!\\)#[ \t]*(?:skip\w*|todo)\b.*", re.IGNORECASE)
_REMARK = re.compile(r"[ \t]#[ \t].*")  # such as how long it took


@dataclass
class _Point:
    """A line that says ``ok`` or ``not ok``."""

    good: bool
    number: int
    name: str
    directive: str
    end: int
    notes: list[str] = field(default_factory=list)
    parts: list[_Point] | None = None  # its subtests, if it has any

    @property
    def message(self) -> str:
        return "\n".join(self.notes).strip()[:MESSAGE_LIMIT]


@dataclass
class _Level:
    points: list[_Point] = field(default_factory=list)
    plan: int | None = None

    def wrong(self, what: str) -> Iterator[str]:
        numbers = [point.number for point in self.points]
        if self.plan is None:
            yield f"{what} have no plan, a line such as 1..{len(numbers)}: did all of them run?"
        elif len(numbers) != self.plan or sorted(numbers) != [*range(1, self.plan + 1)]:
            seen = ", ".join(map(str, numbers[:20])) or "none of them"
            yield f"{what}: 1..{self.plan} was planned, and there is a result for {seen}"


def read_tap(output: bytes) -> Found:
    """Versions 13 and 14 and the older ones. A subtest is indented and comes before its parent."""
    errors: list[str] = []
    levels = [_Level()]
    last: _Point | None = None  # what a remark is about
    fresh, block = -1, ""  # how far the point just before is indented, and its block of details
    at = 0
    for raw in output.split(b"\n"):
        at += len(raw) + 1
        line = raw.decode(errors="replace").rstrip()
        text = line.lstrip(" ")
        indent = len(line) - len(text)
        if block and last:
            if line == f"{block}...":
                block = ""
                continue
            if not line or line.startswith(block):
                last.notes.append(line[len(block) :])
                continue
            block = ""  # nobody ended it, but what is further left does not belong to it
        if text == "---" and 0 <= fresh < indent:
            fresh, block = -1, " " * indent
            continue
        fresh = -1
        depth, rest = divmod(indent, 4)
        known = not rest and depth <= _DEEPEST
        point, plan = _POINT.fullmatch(text), _PLAN.fullmatch(text)
        if known and text.startswith("Bail out!"):
            errors.append(f"the tests gave up: {text}")
        if not known or not (point or plan):
            if not text or text.startswith("# Subtest"):
                last = None
            elif last:  # tools explain a failure in comments, and some in plain text
                last.notes.append(text.removeprefix("# "))
            continue
        levels += [_Level() for _ in range(depth + 1 - len(levels))]
        level = levels[depth]
        if plan:
            last = None
            if level.plan is not None:
                errors.append(f"there is a second plan, {text}: number all tests in one report")
            level.plan = int(plan[1])
        elif point:
            if text.endswith(" {"):
                errors.append(f"subtests that follow their parent cannot be read: {text}")
            number = int(point[2]) if point[2] else len(level.points) + 1
            directive = _DIRECTIVE.search(point[3])
            name = _REMARK.sub("", _DIRECTIVE.sub("", point[3]))
            name = re.sub(r"\\([\\#])", r"\1", name).strip()
            last = _Point(not point[1], number, name, directive[0] if directive else "", at)
            fresh = indent
            level.points.append(last)
            below = levels[depth + 1 :]
            del levels[depth + 1 :]
            if below:
                errors += below[0].wrong(f"the tests in {name or f'test {number}'}")
                errors += _orphans(below[1:])
                last.parts = below[0].points
    errors += _orphans(levels[1:])
    if levels[0].points or levels[0].plan is not None:
        errors += levels[0].wrong("the tests")
    return list(_leaves(levels[0].points, (), "", errors)), errors


def _orphans(levels: Iterable[_Level]) -> list[str]:
    alone = [point.name for level in levels for point in level.points]
    return [f"there is no result for the test around {', '.join(alone[:5])}"] if alone else []


def _leaves(
    points: Iterable[_Point], path: tuple[str, ...], directive: str, errors: list[str]
) -> Iterator[Test]:
    """The tests that have none in them. The others only have to agree with what is in them."""
    for point in points:
        names, reason = (*path, point.name or f"test {point.number}"), point.directive or directive
        name = " > ".join(names)
        if point.parts is None or (not point.parts and (reason or not point.good)):
            outcome = "skipped" if reason else "passed" if point.good else "failed"
            yield Test(name, outcome, reason or point.message, point.end)
            continue
        inside = list(_leaves(point.parts, names, reason, errors))
        if not (point.good or reason or any(test.outcome == "failed" for test in inside)):
            errors.append(f"{name} failed, and no test in it did: {point.message}")
        yield from inside


# -- JUnit XML -----------------------------------------------------------------------------------


def read_junit(data: bytes, where: str) -> Found:
    """One document. What a program printed can be in it, so characters XML has no way to say go."""
    data = re.sub(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]", b"?", data)
    if b"<![CDATA[" not in data:
        data = data.replace(b"]]>", b"]]&gt;")
    try:
        root = ElementTree.fromstring(data)  # noqa: S314 - this is the box of the tests
        if not _tag(root).startswith("testsuite"):
            return [], [f"{where} is no JUnit XML, but <{_tag(root)}>"]
        errors: list[str] = []
        return _suite(root, (), errors), errors
    except (ElementTree.ParseError, ValueError, LookupError, RecursionError) as exc:
        return [], [f"{where} cannot be read as XML: {exc}"]


def _tag(element: ElementTree.Element) -> str:
    return str(element.tag).rpartition("}")[2]


def _count(element: ElementTree.Element, *names: str) -> int:
    values = (element.get(name, "") for name in names)
    return sum(int(value) for value in values if value.isdecimal())


def _suite(suite: ElementTree.Element, path: tuple[str, ...], errors: list[str]) -> list[Test]:
    """The tests in one suite, if they are as many as it says and account for its failures."""
    what = " > ".join(filter(None, path)) or "the report"
    cases = [(c.get("name", ""), _case(c, path)) for c in suite if _tag(c) == "testcase"]
    failed = {name for name, test in cases if test.outcome == "failed"}
    # Go lists a test that has subtests as well, and separates their names with a slash.
    parents = {name[: slash.start()] for name, _ in cases for slash in re.finditer("/", name)}
    for name in sorted(parents & failed):
        if not any(other.startswith(f"{name}/") for other in failed):
            errors.append(f"{name} failed, and no test in it did")
    found = [test for name, test in cases if name not in parents]
    for child in suite:
        if _tag(child).startswith("testsuite"):
            found += _suite(child, (*path, child.get("name", "")), errors)
    listed = sum(_tag(element) == "testcase" for element in suite.iter())
    if _count(suite, "tests") > listed:
        errors.append(f"{what} says that it has {suite.get('tests')} tests, but has {listed}")
    if _count(suite, "failures", "errors") and not any(t.outcome == "failed" for t in found):
        errors.append(f"{what} says that something in it failed, and no test did")
    return found


def _case(case: ElementTree.Element, path: tuple[str, ...]) -> Test:
    parts = [case.get("classname", ""), *path, case.get("name", "")]
    # Many tools repeat the suite in the class, or the class in the name.
    names = [p for i, p in enumerate(parts) if not any(p in after for after in parts[i + 1 :])]
    outcome, message = "passed", ""
    if bad := [child for child in case if _tag(child) in ("failure", "error")]:
        texts = [text for child in bad for text in (child.get("message"), child.text) if text]
        outcome, message = "failed", "\n".join(text.strip() for text in texts)[:MESSAGE_LIMIT]
    if skipped := [child for child in case if _tag(child) == "skipped"]:
        outcome, message = "skipped", skipped[0].get("message") or ""
    return Test(" > ".join(names), outcome, message)


# -- what a result is about ----------------------------------------------------------------------


def proves(name: str, ids: Collection[str]) -> tuple[tuple[str, ...], str]:
    """The criterion that a test names in brackets, and what follows it: the hint for the coder.

    Other brackets do not count, as long as there is one with a criterion. If it belongs to a group,
    the names of the tests in there are not for the coder.
    """
    brackets = list(re.finditer(r"\[\s*([^\[\]]+?)\s*\]", name))
    known = [found for found in brackets if found[1] in ids]
    criteria = tuple(dict.fromkeys(found[1] for found in known or brackets[:1]))
    hint = name[known[-1].end() :].partition(" > ")[0] if known else ""
    if " " not in hint:  # Go has neither spaces nor > in names
        hint = hint.partition("/")[0].replace("_", " ")
    hint = re.sub(r"^[\s:]*(?:[-\u2013\u2014]\s+)?", "", hint.replace("_", " "))
    return criteria, " ".join(hint.split())


def _with_calls(tests: Iterable[Test], marks: Sequence[int]) -> Iterator[Test]:
    """Each test with the calls that were its own, where the order tells.

    ``marks`` says for each call how much had been printed when it began. The calls between two
    results belong to the second one. If several results came at once, nobody knows whose they
    are, unless there was only one call: then it was for all of them.
    """
    before = 0
    in_order = sorted(tests, key=lambda test: test.end)
    for upto, group in groupby(in_order, key=lambda test: bisect_left(marks, test.end)):
        burst, calls = list(group), tuple(map(str, range(before, upto)))
        before = upto
        sure = len(burst) == 1 or len(calls) == 1
        yield from (replace(test, calls=calls) for test in burst) if sure else burst


def _numbered(tests: Iterable[Test]) -> Iterator[Test]:
    """Two tests can have one name, and both of them count."""
    seen: dict[str, int] = {}
    for test in tests:
        seen[test.name] = number = seen.get(test.name, 0) + 1
        yield replace(test, name=f"{test.name} ({number})") if number > 1 else test


# -- the command at work -------------------------------------------------------------------------


class _Run:
    """The tests' command, everything that it prints, and every call that it makes."""

    def __init__(self, send: Send, show: bool) -> None:
        self._send, self._show = send, show
        self.printed = {"out": bytearray(), "err": bytearray()}
        self.marks: list[int] = []  # what had been printed when each call began
        self.stopped: list[str] = []  # why, for each call that had to be

    def follow(self, process: subprocess.Popen[bytes], door: socket.socket) -> None:
        """Until the command has ended. What it started and left behind is not waited for."""
        assert process.stdout and process.stderr  # noqa: S101 - always piped
        self._report = os.fstat(process.stdout.fileno())
        pipes = {process.stdout: "out", process.stderr: "err"}
        with os.fdopen(os.pidfd_open(process.pid)) as over, selectors.DefaultSelector() as selector:
            for pipe in pipes:
                os.set_blocking(pipe.fileno(), False)
                selector.register(pipe, selectors.EVENT_READ)
            selector.register(over, selectors.EVENT_READ)
            selector.register(door, selectors.EVENT_READ)
            while True:
                ready = [key.fileobj for key, _mask in selector.select()]
                for pipe in list(pipes):  # first of all: a result comes before the next call
                    if not self._drain(pipe, pipes[pipe]):
                        selector.unregister(pipe)
                        del pipes[pipe]
                if over in ready:
                    return
                if door in ready:
                    self._serve(door)

    def _drain(self, pipe: IO[bytes], name: str) -> bool:
        """Take in what is there by now. False at the end."""
        kept = self.printed[name]
        while True:
            try:
                data = os.read(pipe.fileno(), 1 << 16)
            except BlockingIOError:
                return True
            if not data:
                return False
            kept += data
            if name == "err":
                del kept[:-MESSAGE_LIMIT]
            elif len(kept) > _OUTPUT_LIMIT:
                raise ValueError(f"the tests printed more than {_OUTPUT_LIMIT // 1024**2} MiB")
            if self._show:
                stream = sys.stdout if name == "out" else sys.stderr
                stream.buffer.write(data)
                stream.flush()

    def _serve(self, door: socket.socket) -> None:
        """One call of ``candidate``. The others wait at the door."""
        link, _address = door.accept()
        with link, link.makefile("rwb") as stream, suppress(OSError):  # it may have been killed
            if not (line := stream.readline()):
                return
            asked = json.loads(line)
            call = [str(len(self.marks)), asked["args"], asked["stdin"], None]
            self.marks.append(len(self.printed["out"]))
            answer = self._send({"call": call}, reply=True)
            if answer["stopped"]:
                with_what = shlex.join(asked["args"])[:200] or "no arguments"
                self.stopped.append(f"{answer['stopped']} when it was started with {with_what}")
            # The report is what the tests say. A program that could write into it would be the one
            # to judge itself, so what nobody took from it goes nowhere.
            ours = [self._report.st_dev, self._report.st_ino]
            for name, place in zip(("out", "err"), asked["places"], strict=True):
                answer[name] = "" if place == ours else answer[name]
            stream.write(json.dumps(answer).encode() + b"\n")


_CALLER = '#!/bin/sh\nexec {} -ISB -X utf8 {} {} "$@"\n'
_START = ("/bin/sh", "-c", 'exec "$@"', "sh")  # so that a missing command is an exit code


def carry_out(
    command: Sequence[str], files: Path, ids: Collection[str], send: Send, *, show: bool = False
) -> Found:
    """Run the tests' command in a copy of ``files``, and find out what it found out.

    ``show``: pass on what it prints, for somebody who watches.
    """
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as place:
        results, tools = Path(place, "results"), Path(place, "bin")
        results.mkdir()
        tools.mkdir()
        door = f"{place}/door"
        script = Path(__file__).with_name("candidate.py")
        words = map(shlex.quote, (sys.executable, str(script), door))
        (tools / "candidate").write_text(_CALLER.format(*words))
        (tools / "candidate").chmod(0o755)
        path = f"{tools}:{os.environ['PATH']}"
        run = _Run(send, show)
        with socket.socket(socket.AF_UNIX) as listener:
            listener.bind(door)
            listener.listen(128)
            with subprocess.Popen(
                [*_START, *command],
                cwd=shutil.copytree(files, f"{place}/acceptance", symlinks=True),
                env={**os.environ, "PATH": path, "RESULTS": str(results)},
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,
            ) as process:
                try:
                    run.follow(process, listener)
                    trouble = []
                except ValueError as exc:
                    trouble = [str(exc)]
                finally:
                    with suppress(ProcessLookupError):  # and with it what it has left behind
                        os.killpg(process.pid, signal.SIGKILL)
                status = process.wait()
        tests, errors = ([], trouble) if trouble else _report(run, results)
    failing = any(test.outcome == "failed" for test in tests)
    if not (tests or errors):
        errors.append(
            f"`{shlex.join(command)}` reported no test. It has to print TAP or JUnit XML, or to "
            "leave JUnit XML as *.xml in the directory $RESULTS"
        )
    if status and not failing:
        errors.append("no test failed, but the command did")
    if run.stopped and not failing:
        errors.append(
            f"the program {run.stopped[0]}, and no test failed: `candidate` ends with exit code "
            "124 then, so look at it"
        )
    if errors:
        last = b"\n".join(bytes(run.printed[name][-1500:]).strip() for name in ("out", "err"))
        errors[-1] += f". The command ended with exit code {status}, and the last it printed is:\n"
        errors[-1] += last.decode(errors="replace").strip() or "(nothing)"
    # Some tools name a test after its file, and that is in another place each time.
    tests = [replace(t, name=t.name.replace(f"{place}/acceptance/", "")) for t in tests]
    about = [(test, *proves(test.name, ids)) for test in _numbered(_with_calls(tests, run.marks))]
    return [replace(test, criteria=c, hint=hint) for test, c, hint in about], errors


def _report(run: _Run, results: Path) -> Found:
    """Files count more than what was printed, which may be anything then."""
    output = bytes(run.printed["out"])
    if files := sorted(path for path in results.rglob("*.xml") if path.is_file()):
        found = [read_junit(path.read_bytes(), path.name) for path in files]
    elif re.match(rb"\s*<(\?xml|testsuite)", output):
        found = [read_junit(output.strip(), "what the tests printed")]
    else:
        found = [read_tap(output)]
    return [t for tests, _ in found for t in tests], [e for _, errors in found for e in errors]


def main() -> None:
    fd, ids, *command = sys.argv[1:]
    link = socket.socket(fileno=int(fd)).makefile("rwb")

    def send(message: dict[str, Any], *, reply: bool = False) -> dict[str, Any]:
        link.write(json.dumps(message).encode() + b"\n")
        link.flush()
        answer = link.readline() if reply else b"{}"
        if not answer:
            os._exit(3)  # the host gave up on this run; there is nobody left to report to
        return dict(json.loads(answer))

    send({"started": True})
    tests, errors = carry_out(command, Path.cwd(), ids.split(","), send)
    for test in tests:
        send({"hints": [test.name, [test.hint] if test.hint else []]})
        send({"test": [test.name, test.criteria, test.hint, test.outcome, test.message]})
        send({"calls": [test.name, test.calls]})
    send({"end": [0, errors]})


if __name__ == "__main__":
    main()
