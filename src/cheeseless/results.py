"""What a test run found, and what follows from it. Pure: no I/O."""

from __future__ import annotations

import ast
import hashlib
import hmac
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field, replace

from cheeseless.contract import Contract

PUBLIC_DIR = "contract/"  # tests that sit next to the spec are public, and shown in full
MIN_TESTS = 2  # per criterion: one may be held back
# Modules a test has no business importing: pytest's innards and cheeseless itself both let a file
# change the verdict instead of only asserting against the program.
_OFF_LIMITS = ("_pytest", "cheeseless")


def rigging(files: Mapping[str, bytes]) -> list[str]:
    """Hidden Python files that can change what pytest reports, not only assert against the program.

    A verdict is only honest if the tests report what pytest really found. A test file, or a
    ``conftest.py``, that defines a ``pytest_*`` hook, sets ``pytest_plugins`` or reaches into
    ``_pytest`` or ``cheeseless`` can make a failing run look green from inside the box the tests
    share with the reporter. Plain fixtures, helpers and a ``conftest.py`` that only holds fixtures
    stay allowed. This stops an honest but lazy author who reaches for a hook; an author who patches
    Python itself is the documented trust assumption, not something a check can catch.
    """
    problems = []
    for path in sorted(files):
        if not path.endswith(".py"):
            continue
        try:
            tree = ast.parse(files[path])
        except (SyntaxError, ValueError):
            continue  # pytest reports a file it cannot even parse; that is caught as an error
        except (RecursionError, MemoryError):
            problems.append(f"{path}: it is nested too deeply to be read")
            continue
        problems += [f"{path}: {reason}" for reason in sorted(_rig_reasons(tree))]
    return problems


def _rig_reasons(tree: ast.Module) -> set[str]:
    reasons: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name.startswith(
            "pytest_"
        ):
            reasons.add(f"remove the pytest hook {node.name}()")
        elif isinstance(node, ast.Name) and node.id == "pytest_plugins" and _assigned(node):
            reasons.add("do not set pytest_plugins")
        elif isinstance(node, ast.Import | ast.ImportFrom):
            for name in _imported(node):
                if name.partition(".")[0] in _OFF_LIMITS:
                    reasons.add(f"do not import {name}")
    return reasons


def _assigned(name: ast.Name) -> bool:
    return isinstance(name.ctx, ast.Store)


def _imported(node: ast.Import | ast.ImportFrom) -> Iterable[str]:
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    return [node.module] if node.module and node.level == 0 else []


@dataclass(frozen=True, slots=True)
class Call:
    """One start of the program under test."""

    args: tuple[str, ...]
    stdin: str
    code: int
    out: str
    err: str
    timed_out: bool = False


@dataclass(frozen=True, slots=True)
class TestResult:
    __test__ = False  # not a pytest class

    id: str
    criteria: tuple[str, ...]
    outcome: str  # "passed", "failed", "skipped" or "not run"
    hint: str = ""
    message: str = ""
    calls: tuple[Call, ...] = ()

    @property
    def criterion(self) -> str:
        """The one criterion this test proves; "" when it does not name exactly one."""
        return self.criteria[0] if len(self.criteria) == 1 else ""

    @property
    def public(self) -> bool:
        return self.id.startswith(PUBLIC_DIR)

    @property
    def passed(self) -> bool:
        return self.outcome == "passed"


@dataclass(frozen=True, slots=True)
class Report:
    """One run of the acceptance tests against one program."""

    tests: tuple[TestResult, ...] = ()
    errors: tuple[str, ...] = ()  # files that could not be collected, or a broken test process
    timed_out: bool = False
    seconds: float = 0.0
    # Every text that the tests may have for the coder, each with a test that has it.
    hints: Mapping[str, str] = field(default_factory=dict)
    calls: tuple[Call, ...] = ()  # those of which nobody knows which test made them

    def failing(self) -> tuple[TestResult, ...]:
        return tuple(t for t in self.tests if not t.passed)


def by_criterion(contract: Contract, report: Report) -> dict[str, list[TestResult]]:
    found: dict[str, list[TestResult]] = {cid: [] for cid in contract.ids}
    for test in report.tests:
        if test.criterion in found:
            found[test.criterion].append(test)
    return found


def malformed(contract: Contract, report: Report) -> list[str]:
    """Problems with the tests themselves, whatever program they ran against."""
    what = "cannot be judged" if contract.tests else "could not be collected"
    problems = [f"{what}: {error}" for error in report.errors]
    if report.timed_out:
        problems.append(
            f"the tests did not finish in {report.seconds / 60:.0f} minutes: they need fewer or "
            "shorter calls"
        )
    if not report.tests and not problems:
        problems.append("there are no tests: put them in acceptance/hidden/test_*.py")
    known = ", ".join(contract.ids)
    one = "must have exactly one @pytest.mark.criterion(...)"
    if contract.tests:
        one = (
            f"must have exactly one criterion in brackets in its name, such as [{contract.ids[0]}]"
        )
    for test in report.tests:
        if not test.criterion and not test.public:
            problems.append(f"{test.id} {one}")
        elif test.criterion and test.criterion not in contract.ids:
            problems.append(f"{test.id} names {test.criterion!r}; the criteria are: {known}")
        if test.outcome == "skipped":
            problems.append(f"{test.id} is skipped or expected to fail; it has to give a verdict")
    for cid, tests in by_criterion(contract, report).items():
        hidden = sum(not t.public for t in tests)
        if hidden < MIN_TESTS and report.tests:
            problems.append(f"criterion {cid} has {hidden} hidden test(s), it needs {MIN_TESTS}")
    return problems


def given(report: Report) -> str:
    """Every argument and input that the program got from the tests, one after the other."""
    calls = [*(call for test in report.tests for call in test.calls), *report.calls]
    return "\n".join(dict.fromkeys(text for call in calls for text in (*call.args, call.stdin)))


def named(report: Report) -> dict[str, str]:
    """Every test, and the criterion that it counts for."""
    return {test.id: test.criterion for test in report.tests}


def other_tests(checked: Mapping[str, str], report: Report) -> list[str]:
    """How the tests of a run differ from the ones that were ``checked``. A test that is missing,
    new or somebody else's makes a verdict of tests that nobody has looked at."""
    if report.timed_out or not checked:
        return []  # it did not get far enough to tell
    now = named(report)
    found = [f"{test} is missing" for test in checked if test not in now]
    found += [f"{test} is new" for test in now if test not in checked]
    return found + [
        f"{test} was for {checked[test] or 'no criterion'} and is for {criterion or 'none'} now"
        for test, criterion in now.items()
        if checked.get(test, criterion) != criterion
    ]


def only_checked(report: Report, hints: Collection[str]) -> Report:
    """``report`` without the hints that are not among ``hints``, those of the run in which the host
    checked the tests. Nobody knows what a text gives away that turned up later."""
    tests = (test if test.hint in hints else replace(test, hint="") for test in report.tests)
    return replace(report, tests=tuple(tests))


def too_weak(contract: Contract, start: Report, nothing: Report) -> list[str]:
    """Criteria whose tests prove nothing, seen by running them where they should fail.

    ``start`` ran on the project before any work, ``nothing`` on a program that does nothing.
    """
    problems = []
    idle = by_criterion(contract, nothing)
    for cid, tests in by_criterion(contract, start).items():
        criterion = next(c for c in contract.criteria if c.id == cid)
        broken = [t.id for t in tests if not t.passed]
        if criterion.regression and broken:
            problems.append(
                f"criterion {cid} is marked as existing behaviour, but fails on the starting "
                f"code: {', '.join(broken[:3])}"
            )
        elif not criterion.regression and tests and not broken:
            problems.append(
                f"criterion {cid} already passes before any work: its tests miss what is new, or "
                "the behaviour exists and the criterion needs 'regression: true'"
            )
        if tests and all(t.passed for t in idle[cid]):
            problems.append(f"criterion {cid} passes for a program that does nothing at all")
    return problems


def held_back(seed: str, contract: Contract, report: Report) -> frozenset[str]:
    """The tests whose failure is not explained: about a third, at least one per criterion.

    The seed is drawn after the tests are locked, so their author cannot steer the choice.
    """
    chosen: set[str] = set()
    for tests in by_criterion(contract, report).values():
        ids = [t.id for t in tests if not t.public]
        ranked = sorted(ids, key=lambda i: hmac.digest(seed.encode(), i.encode(), hashlib.sha256))
        if len(ids) >= MIN_TESTS:
            chosen.update(ranked[: max(1, len(ids) // 3)])
    return frozenset(chosen)


@dataclass(frozen=True, slots=True)
class Verdict:
    """What a run means for the coder. Nothing here names a hidden test."""

    failing: Mapping[str, tuple[str, ...]] = field(default_factory=dict)  # criterion -> hints
    held: tuple[str, ...] = ()  # criteria where only held-back tests fail
    public: tuple[TestResult, ...] = ()  # failing public tests, which may be shown in full

    @property
    def passed(self) -> bool:
        return not (self.failing or self.held or self.public)

    @property
    def failed(self) -> tuple[str, ...]:
        return (*self.failing, *self.held)


def judge(contract: Contract, report: Report, seed: str) -> Verdict:
    """Fail closed: a criterion passes only when every one of its tests ran and passed.

    A run with ``errors`` is not for judging: that is a failure of the tests or of the machine.
    """
    held = held_back(seed, contract, report)
    failing: dict[str, tuple[str, ...]] = {}
    only_held: list[str] = []
    for cid, tests in by_criterion(contract, report).items():
        bad = [t for t in tests if not t.passed]
        open_ones = [t for t in bad if t.id not in held]
        if open_ones or not tests:
            failing[cid] = tuple(t.hint for t in open_ones if t.hint)
        elif bad:
            only_held.append(cid)
    public = tuple(t for t in report.failing() if t.public)
    return Verdict(failing, tuple(only_held), public)


def flaky(first: Report, second: Report) -> list[str]:
    before = {t.id: t.outcome for t in first.tests}
    return [t.id for t in second.tests if before.get(t.id) != t.outcome]


def always(report: Report) -> Call | None:
    """How every start of the program ended, if no test passed and it was the same each time."""
    calls = [*(call for test in report.tests for call in test.calls), *report.calls]
    ends = {(call.code, call.out, call.err) for call in calls}
    if len(ends) != 1 or calls[0].timed_out or any(t.passed for t in report.tests):
        return None
    return calls[0]
