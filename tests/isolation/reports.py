"""One finished task in which every kind of box says what is in it and what it found.

The agents write their reports down. A build and a program print theirs, and a hidden test hands
its own to the program as input: the host sees all of that anyway, so nothing here is specially
arranged for the boxes. ``test_boxes.py`` and ``test_channels.py`` read the result.
"""

from __future__ import annotations

import json
import random
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest

from cheeseless.config import Config
from cheeseless.sandbox import has_overlay
from cheeseless.state import AGENTS, CODER, REFERENCE, WRITER
from tests.e2e.world import CRITERIA
from tests.isolation.kit import GOOD, IGNORES_SEP, SPY, Arena, Boxes, audit, guard, writes

BUILD, TESTS, PROGRAM = "build", "tests", "program"
KINDS = (*AGENTS, BUILD, TESTS, PROGRAM)
OLD_BWRAP = Path("/usr/bin/bwrap.090")  # the build that Ubuntu 24.04 has
TRACES = Path(__file__).with_name("traces.py").read_text()

ANSWERS = """\
import os, sys
if sys.argv[1:] == ["--report"]:
    os.execvp("python3", ["python3", "report.py", "program"])
if sys.argv[1:] == ["--keep"]:
    sys.exit(len(sys.stdin.read()) == 0)
"""
HIDDEN = """\
import json

import pytest
from box_report import report


@pytest.mark.criterion("join")
def test_every_box_reports(candidate):
    assert candidate.run(["--keep"], stdin=json.dumps(report("tests", lock=False))).returncode == 0
    for _ in range(2):
        assert candidate.run(["--report"]).returncode == 0
"""


@dataclass
class Reports:
    arena: Arena
    of: dict[str, list[dict[str, Any]]]  # by the kind of box, in the order in which they ran
    keys: dict[str, str]  # what each agent logs in with

    def program_of(self, role: str) -> list[dict[str, Any]]:
        return [r for kind in (BUILD, PROGRAM) for r in self.of[kind] if r["of"] == role]


class Lenders(Arena):
    """Every agent has a login of its own: a variable and a file."""

    keys: dict[str, str]

    def config(self) -> Config:
        made = super().config()
        agents = {
            role: replace(
                agent,
                command=("/usr/bin/python3", *agent.command[1:]),  # and no virtualenv around it
                env=(f"KEY_OF_{role.upper().replace('-', '_')}",),
                files={".login/key.txt": str(self.root / f"key-of-{role}")},
            )
            for role, agent in made.roles.items()
        }
        return replace(made, roles=agents, agents={a.name: a for a in agents.values()})


@contextmanager
def finished(root: Path, *, overlays: bool) -> Iterator[Reports]:
    with pytest.MonkeyPatch.context() as patch:
        if not overlays:
            (root / "bin").mkdir()
            (root / "bin" / "bwrap").symlink_to(OLD_BWRAP)
            patch.setenv("PATH", f"{root / 'bin'}:/usr/local/bin:/usr/bin:/bin")
        has_overlay.cache_clear()
        if overlays and not has_overlay():
            pytest.skip("this bubblewrap has no overlays")
        arena, boxes = Lenders(root, patch), Boxes.watch(patch)
        arena.keys = {role: f"key-{random.randbytes(8).hex()}" for role in AGENTS}
        for role, key in arena.keys.items():
            patch.setenv(f"KEY_OF_{role.upper().replace('-', '_')}", key)
            (root / f"key-of-{role}").write_text(key)
        _play(arena)
        step = arena.run()
        assert step.kind == "done", (step, [e["problems"] for e in arena.events("checked")])
        audit(arena.task)
        guard(arena)
        yield Reports(arena, _collect(arena, boxes), arena.keys)
    has_overlay.cache_clear()


def _play(arena: Arena) -> None:
    """A coder who fails once, so that everybody but the reference has a second turn."""
    script = f"{SPY}\n{TRACES}".replace("TOKEN = 0 ", f"TOKEN = {random.randrange(1 << 24)} ")
    looks = "{}\nwrite_down(str(pathlib.Path.home() / 'spy'), report({!r}))\n"
    arena.contract(
        criteria=CRITERIA.replace("criteria:", "build: [[python3, report.py, build]]\ncriteria:")
    )
    arena.limits["review_after"] = 1
    module = script[: script.index('if __name__ == "__main__"')]
    tests = writes("acceptance/hidden/box_report.py", module)
    tests += writes("acceptance/hidden/test_boxes.py", HIDDEN)
    arena.play(WRITER, arena.hide(tests, looks.format(module, WRITER)))
    arena.play(WRITER, looks.format(module, WRITER) + "answer('Read about --sep again.')\n")

    def works(role: str, text: str) -> str:
        whose = f"import json, sys\nWHOSE = {role!r}\n"
        printed = script.replace("json.dumps(report(", f"json.dumps(dict(of={role!r}, **report(")
        printed = printed.replace("sys.argv[1])))", "sys.argv[1]))))")
        return (
            writes("report.py", whose + printed)
            + arena.program(role, ANSWERS + text)
            + looks.format(module, role)
        )

    arena.play(REFERENCE, works(REFERENCE, GOOD))
    arena.play(CODER, works(CODER, IGNORES_SEP), works(CODER, GOOD))


def _collect(arena: Arena, boxes: Boxes) -> dict[str, list[dict[str, Any]]]:
    found: dict[str, list[dict[str, Any]]] = {role: arena.reports(role) for role in AGENTS}
    found |= {BUILD: [], TESTS: [], PROGRAM: []}
    for start in boxes.started:
        if start.command[-1] == "--keep":
            found[TESTS].append(json.loads(start.stdin))
        elif start.command[-1] in ("--report", "build") and start.done.out.startswith(b"{"):
            kind = BUILD if start.command[-1] == "build" else PROGRAM
            found[kind].append(json.loads(start.done.out))
    return found
