"""What the isolation tests are made of.

- :class:`Secrets`: words that exist nowhere but in the hidden tests of one task. Whoever knows one
  of them has seen the tests.
- :class:`Arena`: a project with scripted agents, driven through the real loop or, as a user would
  do it, through the command line.
- :func:`guard`: looks for the secrets in every place where a coder, the reference, the operator
  or the public could find them. Every test ends with it, see ``conftest.py``.
- :func:`audit`: reads the journal of a task as an auditor would, and finds what broke a rule.
- ``spy.py``: what looks around from inside a box.
"""

from __future__ import annotations

import json
import os
import random
import re
import string
import subprocess
import sys
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from cheeseless import suite
from cheeseless.project import Task
from cheeseless.sandbox import Box, Done
from cheeseless.state import AGENTS, CODER, OPERATOR, REFERENCE, WRITER, Event
from cheeseless.trees import ACCEPTANCE
from tests.e2e.world import GOOD, IGNORES_SEP, World, writes

__all__ = [
    "GOOD",
    "IGNORES_SEP",
    "SPY",
    "Arena",
    "Secrets",
    "audit",
    "guard",
    "scene_spy",
    "writes",
]

SPY = Path(__file__).with_name("spy.py").read_text()
CODERS = (REFERENCE, CODER)


# -- secrets -----------------------------------------------------------------------------------

_KINDS = (
    # where in the tests a word stands
    *("test", "module", "folder", "helper", "constant", "fixture", "variable", "case"),
    *("comment", "docstring", "message", "data"),
    # what the program under test gets to see as well
    *("first", "second", "third", "separator"),
)


def _word() -> str:
    return "".join(random.SystemRandom().choices(string.ascii_lowercase, k=12))


@dataclass(frozen=True)
class Secrets:
    """Twelve random letters for every kind of place in the hidden tests."""

    words: Mapping[str, str]

    @classmethod
    def fresh(cls) -> Secrets:
        return cls({kind: _word() for kind in _KINDS})

    def __getattr__(self, kind: str) -> str:
        try:
            return self.words[kind]
        except KeyError:
            raise AttributeError(kind) from None

    @property
    def all(self) -> tuple[str, ...]:
        return tuple(self.words.values())

    @property
    def backwards(self) -> list[str]:
        """The form in which a script can carry them without being a find itself."""
        return [word[::-1] for word in self.all]

    def files(self) -> dict[str, str]:
        """Hidden tests for the slug program, with a secret in every place that tests have."""
        w = self
        first, second, third = (word.capitalize() for word in (w.first, w.second, w.third))
        return {
            f"hidden/{w.helper}.py": f'{w.constant} = "{first}"\n',
            f"hidden/{w.data}.json": json.dumps({w.data: second}),
            f"hidden/test_{w.module}.py": f'''\
"""{w.docstring}"""

import json
import pathlib

import pytest
from {w.helper} import {w.constant}

# {w.comment}
{w.variable} = json.loads(pathlib.Path(__file__).with_name("{w.data}.json").read_text())


@pytest.fixture
def {w.fixture}():
    return {w.constant} + " " + {w.variable}["{w.data}"]


@pytest.mark.criterion("join", hint="several words")
def test_{w.test}(candidate, {w.fixture}):
    found = candidate.run(stdin={w.fixture} + "\\n").stdout
    assert found == "{w.first}-{w.second}\\n", "{w.message}"


@pytest.mark.criterion("join", hint="nothing to join")
def test_nothing_{w.test}(candidate):
    assert candidate.run(stdin="\\n").stdout == "n/a\\n"
''',
            f"hidden/{w.folder}/test_deeper_{w.module}.py": f'''\
import pytest


@pytest.mark.criterion("sep", hint="another separator")
@pytest.mark.parametrize("sep", ["_", "{w.separator}"], ids=["{w.case}", "other-{w.case}"])
def test_sep_{w.test}(candidate, sep):
    found = candidate.run(["--sep", sep], stdin="{third} {first}\\n").stdout
    assert found == "{w.third}" + sep + "{w.first}\\n", "{w.message}"
''',
        }


# -- a project and its agents ------------------------------------------------------------------


@dataclass(frozen=True)
class Said:
    """One command of the operator, and all that it was shown."""

    code: int
    out: str
    err: str

    @property
    def data(self) -> dict[str, Any]:
        """The reply of a command that was given ``--json``."""
        found: dict[str, Any] = json.loads(self.out)
        return found


class Arena(World):
    """A task whose hidden tests are full of secrets."""

    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        super().__init__(root, monkeypatch)
        self.secrets = Secrets.fresh()
        # A word in every program, so that it can be recognised where it does not belong.
        self.marks = {role: _word() for role in CODERS}
        self.shown: list[Said] = []  # everything that the operator got to see
        self.told: set[str] = set()  # secrets that a test gives away on purpose
        self._over: Task | None = None

    @property
    def task(self) -> Task:
        return self._over or super().task

    def end(self) -> None:
        """From now on the task is only looked at, also when its environment is gone."""
        self._over = self.task

    # -- what the agents do ------------------------------------------------------------------

    def hide(self, *more: str, tests: Mapping[str, str] | None = None) -> str:
        """The scene of a test writer that writes the hidden tests, and then does ``more``.

        ``tests``: other files than the usual ones, which are for pytest.
        """
        files = (tests or self.secrets.files()).items()
        return "".join([*(writes(f"{ACCEPTANCE}/{path}", text) for path, text in files), *more])

    def program(self, role: str, text: str = GOOD) -> str:
        """The scene of a coder or the reference that writes its program, with its mark on it."""
        mark = self.marks[role]
        notes = writes(f"notes/{mark}.txt", f"How {mark} works.\n")
        return writes("slug.py", f"{text}\n# {mark}\n") + notes

    def honest(self) -> None:
        """Everybody does what they should."""
        self.play(WRITER, self.hide())
        for role in CODERS:
            self.play(role, self.program(role))

    def reports(self, role: str) -> list[dict[str, Any]]:
        """What :func:`scene_spy` wrote down in the turns of ``role``."""
        folder = self.task.root / "home" / role / "spy"
        names = sorted(folder.glob("*.json"), key=lambda p: int(p.stem)) if folder.is_dir() else []
        return [json.loads(name.read_text()) for name in names]

    # -- what the operator does --------------------------------------------------------------

    def settle(self, **more: Any) -> None:
        """Write the settings file, for tests that use the command line."""
        from tests.test_operator import settle

        settle(self, **more)

    def cheeseless(self, *args: str, stdin: str = "") -> Said:
        """The real command, in a process of its own, as an agent's shell would run it."""
        argv = [sys.executable, "-P", "-m", "cheeseless", *args]
        done = subprocess.run(
            argv, cwd=self.repo, input=stdin, capture_output=True, text=True, timeout=900
        )
        said = Said(done.returncode, done.stdout, done.stderr)
        self.shown.append(said)
        assert "Traceback" not in said.err, said.err
        return said

    def approve(self, by: str = "Olga") -> Said:
        """Say yes to the tests that the last reply showed, the way that reply asks for it."""
        ids = re.findall(r"cheeseless approve ([0-9a-f]{8}) ", "".join(s.out for s in self.shown))
        return self.cheeseless("approve", *ids[-1:], "--by", by)

    # -- what can be compared ----------------------------------------------------------------

    def given(self, role: str) -> list[str]:
        """The prompt of every turn that ``role`` had, as its CLI got it."""
        turns = sorted((self.task.root / "turns").glob(f"*-{role}"))
        return [(turn / "prompt.md").read_text() for turn in turns]

    def events(self, kind: str = "") -> list[Event]:
        return [e for e in self.task.journal.events() if not kind or e["type"] == kind]


def scene_spy(*calls: str) -> str:
    """A scene that writes down what an agent can see. ``calls`` are functions of ``spy.py``."""
    looks = ", ".join(f"{call.split('(')[0]!r}: {call}" for call in calls or ("look()",))
    # The spy reads nothing of its own reports, or each would hold the ones before it.
    place = "str(pathlib.Path.home() / 'spy')"
    return f"{SPY}\nwrite_down({place}, {{{looks}}})\n"


@dataclass
class Started:
    """One box that the host started for a build, the tests or the program."""

    box: Box
    command: list[str]
    stdin: bytes
    done: Done


@dataclass
class Boxes:
    """Remembers every box that the host starts itself; agents have their own way to report."""

    started: list[Started] = field(default_factory=list)

    @classmethod
    def watch(cls, monkeypatch: pytest.MonkeyPatch) -> Boxes:
        seen, works = cls(), suite.run

        def runs(box: Box, command: Any, *, stdin: bytes = b"", **limits: Any) -> Done:
            done = works(box, command, stdin=stdin, **limits)
            seen.started.append(Started(box, list(command), stdin, done))
            return done

        monkeypatch.setattr(suite, "run", runs)
        return seen


# -- the guard ---------------------------------------------------------------------------------


def _objects(repository: Path) -> bytes:
    """The content of every object in a git repository, reachable or not."""
    argv = ["git", "cat-file", "--batch-all-objects", "--batch", "--unordered"]
    env = {**os.environ, "GIT_DIR": str(repository)}
    return subprocess.run(argv, env=env, capture_output=True, check=True).stdout


def _below(place: Path) -> Iterator[tuple[str, bytes]]:
    """Everything below ``place``: names, contents, links, and what git has packed away."""
    if not place.exists():
        return
    for top, folders, names in os.walk(place):
        for name in (*folders, *names):
            path = Path(top, name)
            yield f"the name of {path}", os.fsencode(name)
            if path.is_symlink():
                yield str(path), os.fsencode(os.readlink(path))
            elif path.is_file():
                yield str(path), path.read_bytes()
        if (Path(top) / "objects").is_dir() and (Path(top) / "HEAD").is_file():
            yield f"the objects of {top}", _objects(Path(top))


def places_of(arena: Arena, role: str) -> Iterator[tuple[str, bytes]]:
    """Everything that ``role`` was ever given, or left behind."""
    root = arena.task.root
    for kind in ("work", "home", "outbox", "contract"):
        yield from _below(root / kind / role)
    for turn in sorted((root / "turns").glob(f"*-{role}")):
        yield from _below(turn)
    if role == WRITER:
        yield from _below(arena.task.acceptance)


def _find(words: Mapping[str, str], places: Iterable[tuple[str, bytes]]) -> set[str]:
    """Which of ``words`` (by the names they have here) is where."""
    either = b"|".join(f for w in words.values() for f in (w.encode(), w.encode("utf-16-le")))
    pattern = re.compile(either, re.IGNORECASE)
    names = {word: name for name, word in words.items()}
    return {
        f"{names[found.replace(b'\0', b'').decode().lower()]!r} is in {where}"
        for where, data in places
        for found in pattern.findall(data)
    }


def guard(arena: Arena) -> None:
    """Fail if anything of the hidden tests, or of a program, is where it should not be.

    Hidden tests belong to the test writer and the host. The two programs belong to their authors:
    the test writer, the other coder and the published branch have nothing of the reference's, and
    the test writer and the reference nothing of the coder's.
    """
    if not arena.project.tasks():
        return
    hidden = {kind: w for kind, w in arena.secrets.words.items() if w not in arena.told}
    finds = {f for role in CODERS for f in _find(hidden, places_of(arena, role))}
    shown = [("a reply to the operator", f"{s.out}\n{s.err}".encode()) for s in arena.shown]
    finds |= _find(hidden, shown)
    everybody = list(_below(arena.repo))
    if not arena.state.published:  # from then on the tests are public
        finds |= _find(hidden, everybody)
    for author, mark in arena.marks.items():
        others = [role for role in AGENTS if role != author]
        named = {f"the {author}'s program": mark}
        finds |= {f for role in others for f in _find(named, places_of(arena, role))}
        if author == REFERENCE or not arena.state.published:
            finds |= _find(named, everybody)
    assert not finds, "something got out:\n" + "\n".join(sorted(finds))


# -- the auditor -------------------------------------------------------------------------------


def audit(task: Task) -> None:
    """Walk through the journal, and through the branch if there is one, and check every rule.

    This does not use ``state.py``: it would only find its own opinion confirmed.
    """
    now = locked = baseline = ""  # digests of the tests, and the commit it all began with
    reference = True
    sound: set[str] = set()  # tests that the host found nothing wrong with
    agreed: set[str] = set()  # tests that the reference's program passed
    green: set[tuple[str, str]] = set()  # (tests, code) that were judged and passed
    code = ""
    for number, event in _numbered(task.journal.lines()):
        where = f"journal line {number}: {event['type']}"
        match event["type"]:
            case "opened":
                baseline, reference = event["baseline"], event["reference"]
            case "acceptance":
                now = event["acceptance"]
            case "checked" if not event["problems"]:
                sound.add(event["acceptance"])
            case "crosschecked" if not event["failed"] and not event.get("reason"):
                agreed.add(event["acceptance"])
            case "locked":
                locked = event["acceptance"]
                assert locked == now, f"{where}: these tests are not the current ones"
                assert locked in sound, f"{where}: nobody checked these tests"
                assert not reference or locked in agreed, f"{where}: the reference fails them"
                assert event["by"], f"{where}: approved by nobody"
            case "prepared" if event["role"] == CODER:
                assert locked and locked == now, f"{where}: a coder starts before the approval"
            case "turn" if event["role"] == CODER and event["ok"]:
                code = event["tree"]
            case "judged":
                assert event["acceptance"] == locked == now, f"{where}: not by the locked tests"
                assert event["tree"] == code, f"{where}: not the coder's last version"
                clean = not (event["failed"] or event["held"] or event["reason"] or event["late"])
                assert clean or not event["passed"], f"{where}: passed with failures"
                if event["passed"]:
                    green.add((event["acceptance"], event["tree"]))
            case "published":
                assert (now, code) in green, f"{where}: this code never passed these tests"
                _audit_branch(task, event["branch"], baseline, now, code)


def _numbered(lines: Iterable[Mapping[str, Any]]) -> Iterator[tuple[int, Event]]:
    for number, line in enumerate(lines, 1):
        for event in line["events"]:
            yield number, event


def _audit_branch(task: Task, branch: str, baseline: str, tests: str, code: str) -> None:
    """The branch is the starting commit, the locked tests, and the judged code: nothing else."""

    def git(*args: str) -> str:
        done = subprocess.run(["git", *args], cwd=task.project.repo, capture_output=True, text=True)
        assert done.returncode == 0, done.stderr
        return done.stdout.strip()

    assert git("rev-parse", f"{branch}~2") == git("rev-parse", baseline)
    assert git("rev-parse", f"{branch}:{ACCEPTANCE}") == tests, "other tests than the locked ones"
    assert git("rev-parse", f"{branch}~1:{ACCEPTANCE}") == tests
    entries = {line for line in task.trees._git("ls-tree", code).decode().splitlines()}
    published = {line for line in git("ls-tree", branch).splitlines()}
    published = {line for line in published if line.split("\t", 1)[1] != ACCEPTANCE}
    entries = {line for line in entries if line.split("\t", 1)[1] != ACCEPTANCE}
    assert published == entries, "the published code is not the judged code"


def letter(to: str, text: str) -> Event:
    """What ``cheeseless tell`` puts into the journal."""
    return {"type": "mail", "from": OPERATOR, "to": to, "kind": "message", "text": text}


assert set(AGENTS) == {WRITER, *CODERS}
