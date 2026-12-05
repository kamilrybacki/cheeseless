"""The in-sandbox pytest driver and the host-side parsing of its result line.

Shared by the author commands (``author_check``/``author_crosscheck``) and by approval, which
must also run the author's unapproved acceptance code only inside the author-runner sandbox.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from pathlib import Path

from cheeseless.domain.evaluation import (
    CANDIDATE_FIXTURE,
    CRITERION_MARKER,
    HIDDEN_SUITE_SUBDIR,
    CollectedTest,
    SuiteRun,
    TestOutcome,
)
from cheeseless.ports.sandbox import AuthorOutcome, AuthorSandbox

RESULT_MARK = "CHEESELESS-AUTHOR "
# One hidden-suite run: a real slice (hundreds of candidate calls, each in its own overlay)
# took ~280 s on a loaded host, so 300 s timed out and the crosscheck came back with no result.
# The reference build (BUILD_TIMEOUT, 600 s) plus this must stay under MCP_GATE_TIMEOUT.
CHECK_TIMEOUT = 1200.0

# Runs inside the author-runner sandbox as ``python -I -B -c DRIVER collect|run``.
# It collects and (in run mode) executes the hidden suite against the host candidate broker and
# prints one result line. It never imports the host package.
_DRIVER_TEMPLATE = r"""
import base64, json, os, socket, struct, sys, types
import pytest

MARK = "CHEESELESS-AUTHOR "
mode = sys.argv[1]


class Rec:
    def __init__(self):
        self.collected, self.outcomes, self.errors = [], {}, []

    def pytest_configure(self, config):
        config.addinivalue_line("markers", "@@MARKER@@(id): the acceptance criterion tested")

    def pytest_collection_modifyitems(self, items):
        for item in items:
            crit = []
            for m in item.iter_markers("@@MARKER@@"):
                ok = len(m.args) == 1 and not m.kwargs and isinstance(m.args[0], str)
                crit.append(m.args[0] if ok else "<invalid criterion marker>")
            self.collected.append({"node_id": item.nodeid, "criteria": crit})

    def pytest_collectreport(self, report):
        if report.failed:
            self.errors.append(report.nodeid or "<collection>")

    def pytest_runtest_logreport(self, report):
        nid, x = report.nodeid, hasattr(report, "wasxfail")
        if report.when == "teardown":
            if report.failed:
                self.outcomes[nid] = "error"
        elif report.when == "setup":
            if report.failed:
                self.outcomes[nid] = "error"
            elif report.skipped:
                self.outcomes[nid] = "xfailed" if x else "skipped"
        elif report.failed:
            self.outcomes[nid] = "failed"
        elif report.skipped:
            self.outcomes[nid] = "xfailed" if x else "skipped"
        else:
            self.outcomes[nid] = "xpassed" if x else "passed"


class Runner:
    @pytest.fixture(name="@@FIXTURE@@")
    def candidate(self):
        sock = os.environ.get("CHEESELESS_AUTHOR_BROKER")

        class C:
            def run(self, args=(), stdin=None, timeout=None):
                if not sock:
                    raise AssertionError("no candidate broker: no reference is bound")
                req = {"argv": [str(a) for a in args]}
                if stdin is not None:
                    data = stdin.encode() if isinstance(stdin, str) else bytes(stdin)
                    req["stdin"] = base64.b64encode(data).decode("ascii")
                if timeout is not None:
                    req["timeout"] = timeout
                body = json.dumps(req).encode()
                conn = socket.socket(socket.AF_UNIX)
                try:
                    conn.connect(sock)
                    conn.sendall(struct.pack(">I", len(body)) + body)
                    (size,) = struct.unpack(">I", self._read(conn, 4))
                    reply = json.loads(self._read(conn, size))
                except OSError as exc:
                    raise AssertionError("candidate broker unreachable: %s" % exc)
                finally:
                    conn.close()
                if "error" in reply:
                    raise AssertionError("candidate call failed: " + str(reply["error"]))
                return types.SimpleNamespace(returncode=reply["returncode"],
                                             stdout=reply["stdout"], stderr=reply["stderr"])

            @staticmethod
            def _read(conn, size):
                data = b""
                while len(data) < size:
                    chunk = conn.recv(size - len(data))
                    if not chunk:
                        raise AssertionError("candidate broker closed the connection")
                    data += chunk
                return data
        return C()


rec = Rec()
args = ["@@HIDDEN@@", "-p", "no:cacheprovider", "--import-mode=importlib", "-c", os.devnull,
        "--rootdir", os.getcwd(), "-q"]
if mode == "collect":
    args.append("--collect-only")
code = pytest.main(args, plugins=[rec] + ([Runner()] if mode == "run" else []))
print(MARK + json.dumps({"exitstatus": int(code), "collected": rec.collected,
                         "outcomes": rec.outcomes, "collection_errors": rec.errors}))
"""

# The conventions come from the shared constants so the driver cannot drift from the gate.
DRIVER = (
    _DRIVER_TEMPLATE.replace("@@MARKER@@", CRITERION_MARKER)
    .replace("@@FIXTURE@@", CANDIDATE_FIXTURE)
    .replace("@@HIDDEN@@", HIDDEN_SUITE_SUBDIR)
)


def parse_outcome(outcome: AuthorOutcome) -> dict[str, object] | None:
    if outcome.timed_out:
        return None
    for line in reversed(outcome.stdout.splitlines()):
        if line.startswith(RESULT_MARK):
            try:
                data = json.loads(line[len(RESULT_MARK) :])
            except ValueError:
                return None
            return data if isinstance(data, dict) else None
    return None


def suite_from(data: dict[str, object]) -> SuiteRun | None:
    try:
        collected = tuple(
            CollectedTest(str(t["node_id"]), tuple(str(c) for c in t["criteria"]))
            for t in data["collected"]  # type: ignore[attr-defined]
        )
        raw = data["outcomes"]
        outcomes = {str(k): TestOutcome(str(v)) for k, v in raw.items()}  # type: ignore[attr-defined]
        errors = tuple(str(e) for e in data["collection_errors"])  # type: ignore[attr-defined]
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    return SuiteRun(collected=collected, outcomes=outcomes, collection_errors=errors)


def run_driver_on(
    sandbox: AuthorSandbox,
    acceptance: Path,
    mode: str,
    reference: Path | None,
    run_argv: Sequence[str],
    env: Sequence[tuple[str, str]] = (),
) -> SuiteRun | None:
    """Run the driver over an exported acceptance tree inside the author sandbox."""
    command = (sys.executable, "-I", "-B", "-c", DRIVER, mode)
    outcome = sandbox.author_run(
        acceptance, reference, command, env=env, timeout=CHECK_TIMEOUT, candidate=tuple(run_argv)
    )
    data = parse_outcome(outcome)
    return None if data is None else suite_from(data)


__all__ = ["CHECK_TIMEOUT", "DRIVER", "RESULT_MARK", "parse_outcome", "run_driver_on", "suite_from"]
