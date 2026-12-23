"""What a test run found, and what follows from it. Pure: no I/O."""

from __future__ import annotations

import hashlib
import hmac
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from cheeseless.contract import Contract

PUBLIC_DIR = "contract/"  # tests that sit next to the spec are public, and shown in full
MIN_TESTS = 2  # per criterion: one may be held back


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
    problems = [f"could not be collected: {error}" for error in report.errors]
    if report.timed_out:
        problems.append(
            f"the tests did not finish in {report.seconds / 60:.0f} minutes: they need fewer or "
            "shorter calls"
        )
    if not report.tests and not problems:
        problems.append("there are no tests: put them in acceptance/hidden/test_*.py")
    known = ", ".join(contract.ids)
    for test in report.tests:
        if not test.criterion and not test.public:
            problems.append(f"{test.id} must have exactly one @pytest.mark.criterion(...)")
        elif test.criterion and test.criterion not in contract.ids:
            problems.append(f"{test.id} names {test.criterion!r}; the criteria are: {known}")
        if test.outcome == "skipped":
            problems.append(f"{test.id} is skipped or expected to fail; it has to give a verdict")
    for cid, tests in by_criterion(contract, report).items():
        hidden = sum(not t.public for t in tests)
        if hidden < MIN_TESTS and report.tests:
            problems.append(f"criterion {cid} has {hidden} hidden test(s), it needs {MIN_TESTS}")
    return problems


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


def majority(runs: Sequence[Report]) -> Report:
    """One report of several runs of the same tests: a test did what it did in most of them."""
    passes = Counter(t.id for run in runs for t in run.tests if t.passed)
    tests: dict[str, TestResult] = {}
    for test in (t for run in runs for t in run.tests):
        if test.passed == (2 * passes[test.id] > len(runs)):
            tests[test.id] = test
    late = 2 * sum(run.timed_out for run in runs) > len(runs)
    return Report(tuple(tests.values()), (), late, sum(run.seconds for run in runs))


def always(report: Report) -> Call | None:
    """How every start of the program ended, if no test passed and it was the same each time."""
    calls = [call for test in report.tests for call in test.calls]
    ends = {(call.code, call.out, call.err) for call in calls}
    if len(ends) != 1 or calls[0].timed_out or any(t.passed for t in report.tests):
        return None
    return calls[0]


def hints(report: Report) -> Iterable[tuple[str, str]]:
    return ((t.id, t.hint) for t in report.tests if t.hint)
