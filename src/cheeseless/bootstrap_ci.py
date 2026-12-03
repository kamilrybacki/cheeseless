"""Composition root for the CI judge commands (``ci-export`` and ``ci-judge``).

Kept apart from ``bootstrap`` so that module stays small. Exit codes: 0 PASS,
1 FAIL or BLOCKED, 2 usage or infrastructure error (including an invalid bundle),
3 FREEZE_DRIFT. Only the public verdict form goes to stdout; the closed ``reason`` and
all diagnostics go to stderr and never carry hidden material.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import re
import secrets
import sys
from pathlib import Path

from cheeseless.adapters.outbound.ci.github_ledger import (
    LedgerMalformed,
    LedgerSeeder,
    LedgerTransport,
    TransportError,
    UrllibLedgerSeeder,
    UrllibLedgerTransport,
)
from cheeseless.adapters.outbound.ci.ledger_counter import LedgerCounter
from cheeseless.adapters.outbound.ci.ledger_seed import SeedError, seed_ledger
from cheeseless.adapters.outbound.config.limits import load_limits
from cheeseless.adapters.outbound.git.repository import GitRepository
from cheeseless.adapters.outbound.runner.pytest_runner import PytestRunner
from cheeseless.adapters.outbound.sandbox.bwrap import BwrapSandbox
from cheeseless.adapters.outbound.store.file_store import FileStore, store_root
from cheeseless.app.authoring import author_check
from cheeseless.app.ci_branch import BranchOutcome, check_branch, check_payload
from cheeseless.app.ci_gate import build_checks, resolve_author
from cheeseless.app.ci_judge import CiVerdict, FreezeDrift, JudgeReason, judge
from cheeseless.app.ci_route import resolve_route
from cheeseless.bootstrap import _ensure_outside, _state_home, load_toolchain
from cheeseless.ci_bundle import (
    BudgetLedgerRef,
    Bundle,
    BundleError,
    decode_bundle,
    decode_bundle_b64,
    encode_bundle,
)
from cheeseless.domain.authoring import author_output_line
from cheeseless.domain.budget import Pool
from cheeseless.domain.budget_ledger import (
    LedgerIdentity,
    branch_for,
    ledger_repo,
    new_claim,
    run_key,
)
from cheeseless.domain.status import Status
from cheeseless.ports.store import StoreError

BUNDLE_ENV = "CHEESELESS_CI_BUNDLE"
BUDGET_TOKEN_ENV = "CHEESELESS_BUDGET_TOKEN"  # noqa: S105 - an env var name
# Set by the Actions runner for the judged repository; never taken from the PR.
EVENT_ENV = ("GITHUB_REPOSITORY_ID", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT")
EXIT_PASS = 0
EXIT_FAIL = 1
EXIT_USAGE = 2
EXIT_FREEZE_DRIFT = 3
_SHA = re.compile(r"[0-9a-f]{40}")


def _err(message: str) -> None:
    print(message, file=sys.stderr)


def _lineage_disputes(store: FileStore, lineage_id: str) -> int:
    return sum(1 for rec in store.disputes() if rec.lineage_id == lineage_id)


def ci_bundle_check(args: argparse.Namespace) -> int:
    """Host-only: fail closed when the bundle predates a dispute filed for its lineage."""
    repo = GitRepository.discover(Path.cwd())
    try:
        bundle = _load_bundle(args.bundle_file)
        store = FileStore(store_root(repo.common_dir(), _state_home(args.state_dir)))
        current = _lineage_disputes(store, bundle.frozen.task.lineage_id)
        active = store.active_task_id()
    except (BundleError, StoreError) as exc:
        _err(f"ci-bundle-check refused: {exc}")
        return EXIT_FAIL
    if bundle.frozen.task.task_id != active:
        _err(
            "ci-bundle-check: the bundle is stale (its task is no longer the active task); "
            "re-export with ci-export and replace the CI secret"
        )
        return EXIT_FAIL
    if current != bundle.disputes:
        _err(
            f"ci-bundle-check: the bundle is stale ({bundle.disputes} disputes at export, "
            f"{current} now); re-export with ci-export and replace the CI secret"
        )
        return EXIT_FAIL
    print("bundle is current")
    return EXIT_PASS


def ci_export(args: argparse.Namespace) -> int:
    out: Path = args.out
    repo = GitRepository.discover(Path.cwd())
    try:
        _ensure_outside(out.parent / out.name, repo, "the CI bundle")
    except RuntimeError as exc:
        _err(f"ci-export refused: {exc}")
        return EXIT_USAGE
    store = FileStore(store_root(repo.common_dir(), _state_home(args.state_dir)))
    task_id = store.active_task_id()
    if task_id is None:
        _err("ci-export failed: no frozen task")
        return EXIT_USAGE
    if store.session_disputed(task_id):
        _err("ci-export refused: the session ended in a dispute")
        return EXIT_USAGE
    frozen, seed = store.load_task(task_id)
    limit = store.budget(frozen.task.lineage_id, Pool.CI).limit
    ledger = BudgetLedgerRef(
        repo=args.budget_repo, branch=branch_for(frozen.task.lineage_id), root=args.budget_root
    )
    try:
        raw = encode_bundle(
            frozen,
            seed,
            store.hmac_key(),
            ci_limit=limit,
            budget=ledger,
            disputes=_lineage_disputes(store, frozen.task.lineage_id),
        )
    except BundleError as exc:
        _err(f"ci-export refused: {exc}")
        return EXIT_USAGE
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        fd = os.open(out, flags, 0o600)
    except OSError as exc:
        _err(f"ci-export failed: cannot create the bundle file: {exc.strerror}")
        return EXIT_USAGE
    with os.fdopen(fd, "wb") as handle:
        handle.write(raw)
    print(f"wrote CI bundle for task {task_id} (not printed; keep it secret)")
    return EXIT_PASS


def _load_bundle(bundle_file: Path | None) -> Bundle:
    if bundle_file is not None:
        try:
            return decode_bundle(bundle_file.read_bytes())
        except OSError as exc:
            raise BundleError(f"cannot read the bundle file: {exc.strerror}") from exc
    text = os.environ.get(BUNDLE_ENV, "")
    if not text:
        raise BundleError(f"no bundle: set {BUNDLE_ENV} or pass --bundle-file")
    return decode_bundle_b64(text)


def _emit(verdict_public: dict[str, object], as_json: bool) -> None:
    if as_json:
        print(json.dumps(verdict_public, indent=2, sort_keys=True))
        return
    print(verdict_public["status"])
    for crit in verdict_public["criteria"]:  # type: ignore[attr-defined]
        print(f"  {crit['id']}: {crit['status']}")


def make_ledger_transport(repo: str, token: str) -> LedgerTransport:
    """The real ledger transport (tests substitute an in-memory one)."""
    return UrllibLedgerTransport(repo, token)


def _make_counter(bundle: Bundle, token: str) -> LedgerCounter:
    """The CI budget counter pinned by the bundle. ``ValueError`` on any bad input."""
    if not token:
        raise ValueError(f"no budget token: set {BUDGET_TOKEN_ENV}")
    missing = [name for name in EVENT_ENV if not os.environ.get(name)]
    if missing:
        raise ValueError(f"missing workflow event variables: {', '.join(missing)}")
    repo_id, run_id, attempt = (os.environ[name] for name in EVENT_ENV)
    identity = LedgerIdentity(repo_id=repo_id, lineage=bundle.frozen.task.lineage_id)
    key = run_key(run_id, attempt)
    return LedgerCounter(
        make_ledger_transport(bundle.budget.repo, token),
        store_key=bundle.key,
        identity=identity,
        branch=bundle.budget.branch,
        root=bundle.budget.root,
        limit=bundle.ci_limit,
        run_key=key,
        claim=new_claim(secrets.token_bytes(16)),
    )


def _confirmed(verdict: CiVerdict, counter: LedgerCounter) -> CiVerdict:
    """Every charged verdict stands only while its charge is still on the chain (fail closed).

    A lost charge is an incident whatever the outcome, so a FAIL is re-checked too.
    """
    if not counter.charged and verdict.status is not Status.PASS:
        return verdict
    if counter.confirm_still_on_chain():
        return verdict
    return dataclasses.replace(verdict, status=Status.BLOCKED, reason=JudgeReason.INFRA_ERROR)


def ci_judge(args: argparse.Namespace) -> int:
    # The budget token leaves the environment first, before anything can spawn a process.
    token = os.environ.pop(BUDGET_TOKEN_ENV, "")
    for name, value in (("--base", args.base), ("--head", args.head)):
        if not _SHA.fullmatch(value):
            _err(f"ci-judge: {name} must be a full 40-character lowercase commit SHA")
            return EXIT_USAGE
    try:
        bundle = _load_bundle(args.bundle_file)
        counter = _make_counter(bundle, token)
    except BundleError as exc:
        _err(f"ci-judge refused: {exc}")
        return EXIT_USAGE
    except ValueError as exc:  # messages never include the token
        _err(f"ci-judge refused: invalid budget ledger configuration: {exc}")
        return EXIT_USAGE
    finally:
        del token
    try:
        repo = GitRepository.discover(Path.cwd())
        verdict = judge(
            repo,
            PytestRunner(),
            BwrapSandbox(protected=[repo.root], toolchain=load_toolchain(repo)),
            bundle.frozen,
            bundle.key,
            counter=counter,
            base_commit=args.base,
            head_commit=args.head,
            timeout=args.timeout,
        )
        verdict = _confirmed(verdict, counter)
    except FreezeDrift:
        _err("FREEZE_DRIFT: the default branch acceptance/ tree differs from the frozen task")
        return EXIT_FREEZE_DRIFT
    except Exception as exc:  # noqa: BLE001 - never leak details; fail closed
        _err(f"ci-judge failed: {type(exc).__name__}")
        return EXIT_USAGE
    finally:
        for alert in counter.alerts:
            _err(alert)
    if counter.observed is not None:
        _err(f"budget used {counter.observed} of {bundle.ci_limit}")
    _err(f"reason: {verdict.reason}")
    _emit(verdict.public(), args.json)
    return EXIT_PASS if verdict.status is Status.PASS else EXIT_FAIL


def make_ledger_seeder(repo: str, token: str) -> LedgerSeeder:
    return UrllibLedgerSeeder(repo, token)


def _seed(args: argparse.Namespace, token: str) -> int:
    if not token:
        _err(f"ci-budget-init failed: set {BUDGET_TOKEN_ENV} to a token for the ledger repo")
        return EXIT_USAGE
    repo = GitRepository.discover(Path.cwd())
    store = FileStore(store_root(repo.common_dir(), _state_home(args.state_dir)))
    task_id = store.active_task_id()
    if task_id is None:
        _err("ci-budget-init failed: no frozen task")
        return EXIT_USAGE
    lineage = store.load_task(task_id)[0].task.lineage_id
    try:
        # Both identifiers are checked here, before the seeder sends any request.
        repo_name = ledger_repo(args.budget_repo)
        identity = LedgerIdentity(repo_id=args.repo_id, lineage=lineage)
        result = seed_ledger(
            make_ledger_seeder(repo_name, token),
            store_key=store.hmac_key(),
            identity=identity,
            branch=branch_for(lineage),
        )
    except (SeedError, ValueError) as exc:  # messages never include the key or token
        _err(f"ci-budget-init refused: {exc}")
        return EXIT_USAGE
    except LedgerMalformed:
        _err("ci-budget-init failed: the ledger returned a malformed response")
        return EXIT_USAGE
    except TransportError as exc:  # fixed messages: an HTTP status or an exception name
        _err(f"ci-budget-init failed: cannot reach the ledger ({exc})")
        return EXIT_USAGE
    state = "seeded" if result.created else "already seeded"
    _err(f"{state} {branch_for(lineage)} in {repo_name}")
    _err(f"next: cheeseless ci-export --budget-repo {repo_name} --budget-root {result.root} ...")
    print(result.root)
    return EXIT_PASS


def ci_budget_init(args: argparse.Namespace) -> int:
    """Seed the CI budget ledger for the frozen task; prints only the root commit SHA."""
    # The budget token leaves the environment first, before anything can spawn a process.
    token = os.environ.pop(BUDGET_TOKEN_ENV, "")
    try:
        return _seed(args, token)
    except Exception as exc:  # noqa: BLE001 - local setup (repository, store); never a trace
        _err(f"ci-budget-init failed: {type(exc).__name__}")
        return EXIT_USAGE
    finally:
        del token


def _write_author_output(path: str, outcome: BranchOutcome) -> None:
    """Append ``author=<status>`` to the job-output file, only when the author check ran.

    The line is built from a fixed enum table (``author_output_line``), so no problem text and
    nothing from the pull request can reach the output. A missing line is read as
    ``unavailable`` by ``ci-gate``."""
    if not path or outcome.author is None:
        return
    try:
        with open(path, "a", encoding="utf-8") as out:
            out.write(author_output_line(outcome.author))
    except OSError as exc:
        _err(f"ci-branch: could not write the author status: {type(exc).__name__}")


def ci_branch(args: argparse.Namespace) -> int:
    """Branch-class and changed-path check; no secrets, no budget, no implementation verdict."""
    for name, value in (("--base", args.base), ("--head", args.head)):
        if not _SHA.fullmatch(value):
            _err(f"ci-branch: {name} must be a full 40-character lowercase commit SHA")
            return EXIT_USAGE
    try:
        repo = GitRepository.discover(Path.cwd())
        author = None
        if not args.no_author_check:
            sandbox = BwrapSandbox(protected=[repo.root], toolchain=load_toolchain(repo))
            limits = load_limits(forbidden=(repo.root, repo.common_dir()))
            author = lambda head: author_check(  # noqa: E731
                repo, sandbox, head, contain_failures=True, limits=limits
            )
        outcome = check_branch(repo, args.branch, args.base, args.head, author_check=author)
    except Exception as exc:  # noqa: BLE001 - fail closed, never a trace
        if args.check_payload:
            failed = BranchOutcome(False, "check_failed", "unknown")
            print(json.dumps(check_payload(failed, args.head), sort_keys=True))
            return EXIT_PASS
        _err(f"ci-branch failed: {type(exc).__name__}")
        return EXIT_USAGE
    _write_author_output(args.author_output, outcome)
    if args.check_payload:
        print(json.dumps(check_payload(outcome, args.head), sort_keys=True))
        return EXIT_PASS
    public = outcome.public()
    if args.json:
        print(json.dumps(public, indent=2, sort_keys=True))
    else:
        print("ok" if outcome.ok else f"refused: {outcome.reason}")
        for path in outcome.rejected:
            print(f"  {path}")
        for note in outcome.advisory:
            print(f"  advisory: {note}")
    return EXIT_PASS if outcome.ok else EXIT_FAIL


def ci_route(args: argparse.Namespace) -> int:
    """Validate the live PR (JSON list on stdin); print the routing. No secrets, no verdict."""
    if not _SHA.fullmatch(args.head):
        _err("ci-route: --head must be a full 40-character lowercase commit SHA")
        return EXIT_USAGE
    try:
        prs = json.loads(sys.stdin.read())
        prs = prs if isinstance(prs, list) else []
    except ValueError:
        prs = []
    route = resolve_route(prs, args.head, args.default_branch, args.repo)
    print(json.dumps(route.public(), sort_keys=True))
    return EXIT_PASS if route.ok else EXIT_FAIL


def _read_json(path: str) -> object:
    """A JSON file, or None when it is missing, unreadable or not JSON (fail closed)."""
    if not path:
        return None
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None


def ci_gate(args: argparse.Namespace) -> int:
    """Print the check bodies to publish (JSON list); the first is the required gate check."""
    if not _SHA.fullmatch(args.head):
        _err("ci-gate: --head must be a full 40-character lowercase commit SHA")
        return EXIT_USAGE
    checks = build_checks(
        args.head,
        args.branch_class,
        _read_json(args.policy),
        args.judge_code,
        _read_json(args.verdict),
        current_base=args.current_base,
        guards_ok=args.guards_ok == "true",
        author=resolve_author(args.author, args.evaluate_result),
    )
    print(json.dumps(checks, sort_keys=True))
    return EXIT_PASS


def run(args: argparse.Namespace) -> int:
    commands = {
        "ci-export": ci_export,
        "ci-bundle-check": ci_bundle_check,
        "ci-judge": ci_judge,
        "ci-budget-init": ci_budget_init,
        "ci-branch": ci_branch,
        "ci-route": ci_route,
        "ci-gate": ci_gate,
    }
    return commands[args.command](args)


__all__ = [
    "BUDGET_TOKEN_ENV",
    "BUNDLE_ENV",
    "ci_branch",
    "ci_bundle_check",
    "ci_budget_init",
    "ci_export",
    "ci_gate",
    "ci_route",
    "ci_judge",
    "make_ledger_seeder",
    "make_ledger_transport",
    "run",
]
