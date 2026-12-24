"""Runs inside the test writer's box, as ``/cheeseless/try-tests``: its tests on a program, now.

``try-tests [PYTEST ARGS...] [-- PROGRAM...]`` gives the tests the same ``candidate`` as the real
run, but starts the program right here, each time in a fresh copy of the project. So a wrong
expectation shows before the turn is over.
"""

from __future__ import annotations

import base64
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from cheeseless.contract import CRITERIA_FILE, SPEC_FILE, Contract, ContractError, parse
from cheeseless.inside.tests import OPTIONS, Host, Recorder
from cheeseless.results import Report, TestResult, malformed

CALL_SECONDS = 60
START = ("/bin/sh", "-c", 'exec "$@"', "sh")  # so that a missing command is an exit code


class Here(Host):
    """Stands in for the host: starts the program itself, and leaves the news to pytest."""

    def __init__(self, program: Sequence[str], env: Mapping[str, str], project: str) -> None:
        self._program, self._env, self._project = program, env, project

    def send(self, message: dict[str, Any], *, reply: bool = False) -> dict[str, Any]:
        if not reply:
            return {}
        _test, args, stdin, limit = message["call"]
        limit = min(limit or CALL_SECONDS, CALL_SECONDS)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as place:
            fresh = {name: tempfile.mkdtemp(dir=place) for name in ("HOME", "TMPDIR")}
            try:
                done = subprocess.run(
                    [*START, *self._program, *args],
                    input=base64.b64decode(stdin),
                    capture_output=True,
                    timeout=limit,
                    cwd=shutil.copytree(self._project, f"{place}/work", symlinks=True),
                    env={**os.environ, **fresh, **self._env},
                )
            except subprocess.TimeoutExpired:
                return {"stopped": f"was still running after {limit:g} s"}
        code = done.returncode if done.returncode >= 0 else 128 - done.returncode
        out, err = (base64.b64encode(text).decode() for text in (done.stdout, done.stderr))
        return {"stopped": "", "code": code, "out": out, "err": err}


def _sent_back(contract: Contract, recorder: Recorder) -> str:
    """What the host would complain about, whatever the program is."""
    found = recorder.tests.values()
    tests = tuple(TestResult(t.id, tuple(t.criteria), t.outcome, t.hint) for t in found)
    problems = malformed(contract, Report(tests, tuple(recorder.errors)))
    listed = "".join(f"\n- {problem}" for problem in problems)
    return f"\nThe host would send these tests back:{listed}" if problems else ""


def _absolute(word: str) -> str:
    """A file that the caller names as seen from here, by a name that holds elsewhere too."""
    path, colons, rest = word.partition("::")
    return os.path.abspath(path) + colons + rest if os.path.exists(path) else word


def main() -> None:
    words = [_absolute(word) for word in sys.argv[1:]]
    cut = words.index("--") if "--" in words else len(words)
    options, program = words[:cut], words[cut + 1 :]
    os.chdir("/work/acceptance")
    try:
        texts = [Path("contract", name).read_text() for name in (CRITERIA_FILE, SPEC_FILE)]
        contract = parse(*texts)
    except (ContractError, OSError) as exc:
        sys.exit(f"The contract cannot be used as it is: {exc}")
    steps, start = ((), program) if program else (contract.build, contract.run)
    built = "".join(f"`{shlex.join(step)}`, then " for step in steps)
    print(
        f"A trial with {built}`{shlex.join(start)}`, in a fresh copy of /work for each call. What "
        "counts is the host's run: there each start gets a box of its own, without network.",
        flush=True,
    )
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as place:
        project = f"{place}/work"
        away = {"/work": {"acceptance", ".git"}}
        shutil.copytree("/work", project, symlinks=True, ignore=lambda top, _: away.get(top, set()))
        for step in steps:
            command, env = [*START, *step], {**os.environ, **contract.env}
            made = subprocess.run(command, cwd=project, env=env, capture_output=True)
            if made.returncode != 0:
                sys.exit(
                    f"{(made.stdout + made.stderr).decode(errors='replace')[-3000:]}\n"
                    f"`{shlex.join(step)}` failed here, where it may lack the network that the "
                    "host's build has. Try your tests on a prototype instead: "
                    "/cheeseless/try-tests -- PROGRAM..."
                )
        sys.path += ["/work/acceptance/hidden", "/work/acceptance/contract"]
        recorder = Recorder(Here(start, contract.env, project))
        args = [*OPTIONS, "--tb=short", "-o", "testpaths=hidden contract", *options]
        code = pytest.main(args, plugins=[recorder])
        if not options:  # it saw all of them
            print(_sent_back(contract, recorder))
        sys.exit(code)
