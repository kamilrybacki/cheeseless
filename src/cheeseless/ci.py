"""Judge a commit by the acceptance tests it carries. For CI, once a branch is published.

The tests are public by then, so failures are shown in full. Exit codes: 0 every criterion
passes, 1 something fails, 2 this machine could not find out.
"""

from __future__ import annotations

import sys
from pathlib import Path

from cheeseless import suite
from cheeseless.config import Config, ConfigError, load
from cheeseless.contract import ContractError
from cheeseless.drivers import clean
from cheeseless.project import Project, Task
from cheeseless.prompts import in_full
from cheeseless.results import by_criterion
from cheeseless.sandbox import SandboxError, scratch
from cheeseless.trees import ACCEPTANCE, GitError, find_repository


def main(start: Path, commit: str) -> int:
    try:
        project = Project(find_repository(start))  # anywhere: these tests are public
        with scratch(prefix="cheeseless-ci-") as tmp:
            return _judge(Task(project, tmp), load(project.repo), commit)
    except (SandboxError, ConfigError, GitError, OSError) as exc:
        hint = "`cheeseless doctor` checks this machine"
        print(f"cheeseless: nothing was judged: {exc} ({hint})", file=sys.stderr)
        return 2


def _judge(task: Task, config: Config, commit: str) -> int:
    trees, limits = task.trees, config.limits
    found = trees.head(commit)
    acceptance = trees.subtree(found, ACCEPTANCE)
    try:
        contract = task.contract(acceptance)
    except ContractError as exc:
        print(f"{commit} has no usable contract in {ACCEPTANCE}/: {exc}")
        return 1
    print(f"{contract.task} at {found[:10]}\n", flush=True)
    tests = trees.export(acceptance, task.root / "tests")
    code = trees.export(trees.without(trees.subtree(found, ""), ACCEPTANCE), task.root / "code")
    built = suite.build(contract, code, config.sandbox, timeout=limits.build_minutes * 60)
    if not built.ok:
        print(f"The project does not build:\n\n{clean(built.log)}")
        return 1
    report = suite.run_suite(
        contract,
        tests,
        code,
        config.sandbox,
        timeout=limits.suite_minutes * 60,
        call_timeout=limits.call_seconds,
    )
    good = True
    for criterion, results in by_criterion(contract, report).items():
        passed = sum(t.passed for t in results)
        fine = bool(results) and passed == len(results)
        good = good and fine
        print(f"{'pass' if fine else 'FAIL'}  {criterion}: {passed} of {len(results)} tests pass")
    if failing := report.failing():
        print(f"\n{clean(in_full(failing, report.calls))}")
    for error in report.errors:
        print(f"\nThe tests could not be run as they are: {clean(error)}")
    if report.timed_out:
        print(f"\nStopped after {limits.suite_minutes:g} minutes.")
    good = good and not (failing or report.errors or report.timed_out)
    print(f"\n{'Every criterion passes.' if good else 'This commit does not pass.'}")
    return 0 if good else 1
