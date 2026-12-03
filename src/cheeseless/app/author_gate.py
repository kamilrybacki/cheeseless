"""Author-role operations as the agent-reachable surface sees them.

Each function snapshots the author's worktree, runs the use case and returns either its
result or a catalogued ``GateError``. Raw exception text never leaves: it may name
hidden or unapproved content.
"""

from __future__ import annotations

import logging
import traceback
from pathlib import Path

from cheeseless.app.authoring import (
    AuthorCheckResult,
    AuthorError,
    AuthorStore,
    author_check,
    author_crosscheck,
    freeze_propose,
    spec_of,
)
from cheeseless.app.dev_session import record_spec_done
from cheeseless.app.freeze import read_contract
from cheeseless.domain.authoring import CrosscheckRecord, Proposal, TaskPhase
from cheeseless.domain.dev_session import DevSessionError, DevState
from cheeseless.domain.errors import ErrorCode, ErrorDetails, GateError, gate_error
from cheeseless.domain.limits import DEFAULT, ContractLimits, ContractValidationError
from cheeseless.ports.dev_session import DevSessionStore
from cheeseless.ports.repository import Repository
from cheeseless.ports.sandbox import AuthorSandbox

_log = logging.getLogger(__name__)


def _infra_error(operation: str, exc: Exception) -> GateError:
    """Log the cause for the operator, then return the catalogued error.

    Only the exception type and the raising frame are logged: the message may name
    hidden content, and the operator must not see it while the tests are hidden.
    """
    frames = traceback.extract_tb(exc.__traceback__)
    where = f"{Path(frames[-1].filename).name}:{frames[-1].lineno}" if frames else "?"
    _log.error("author gate %s: infra_error (%s at %s)", operation, type(exc).__name__, where)
    return gate_error(ErrorCode.INFRA_ERROR)


def _refused(exc: ContractValidationError) -> GateError:
    """author_refused carrying the content-free contract diagnostic (ADR 0021)."""
    return gate_error(
        ErrorCode.AUTHOR_REFUSED,
        details=ErrorDetails(
            contract_rule=exc.rule.value,
            criterion_id=exc.criterion_id or "",
            limit=exc.limit,
            actual=exc.actual,
        ),
    )


def _blocked(
    repo: Repository, store: AuthorStore, source: str, limits: ContractLimits = DEFAULT
) -> bool:
    try:
        contract = read_contract(repo, source, limits=limits)
        state = store.authoring_state(contract.lineage_id, spec_of(contract))
    except Exception:  # noqa: BLE001
        return False
    return state.phase is TaskPhase.REFERENCE_BLOCKED


def gate_author_check(
    repo: Repository,
    sandbox: AuthorSandbox,
    store: AuthorStore,
    worktree: Path,
    *,
    limits: ContractLimits = DEFAULT,
) -> AuthorCheckResult | GateError:
    try:
        return author_check(repo, sandbox, repo.snapshot(worktree), store=store, limits=limits)
    except ContractValidationError as exc:
        return _refused(exc)
    except AuthorError:
        return gate_error(ErrorCode.AUTHOR_REFUSED)
    except Exception as exc:  # noqa: BLE001
        return _infra_error("author_check", exc)


def gate_author_crosscheck(
    repo: Repository,
    sandbox: AuthorSandbox,
    store: AuthorStore,
    worktree: Path,
    *,
    limits: ContractLimits = DEFAULT,
) -> CrosscheckRecord | GateError:
    source = ""
    try:
        source = repo.snapshot(worktree)
        return author_crosscheck(repo, sandbox, store, source, limits=limits)
    except ContractValidationError as exc:
        return _refused(exc)
    except AuthorError as exc:
        if exc.kind == "no_reference" and _blocked(repo, store, source, limits):
            return gate_error(ErrorCode.REFERENCE_BLOCKED)
        return gate_error(ErrorCode.AUTHOR_REFUSED)
    except Exception as exc:  # noqa: BLE001
        return _infra_error("author_crosscheck", exc)


def gate_freeze_propose(
    repo: Repository, store: AuthorStore, worktree: Path, *, limits: ContractLimits = DEFAULT
) -> Proposal | GateError:
    try:
        return freeze_propose(repo, store, repo.snapshot(worktree), limits=limits)
    except ContractValidationError as exc:
        return _refused(exc)
    except AuthorError:
        return gate_error(ErrorCode.AUTHOR_REFUSED)
    except Exception as exc:  # noqa: BLE001
        return _infra_error("freeze_propose", exc)


def gate_spec_done(
    repo: Repository,
    store: DevSessionStore,
    worktree: Path,
    lineage_id: str,
    *,
    limits: ContractLimits = DEFAULT,
) -> DevState | GateError:
    try:
        return record_spec_done(repo, store, repo.snapshot(worktree), lineage_id, limits=limits)
    except ContractValidationError as exc:
        return _refused(exc)
    except (DevSessionError, AuthorError):
        return gate_error(ErrorCode.AUTHOR_REFUSED)
    except Exception as exc:  # noqa: BLE001
        return _infra_error("spec_done", exc)


__all__ = ["gate_author_check", "gate_author_crosscheck", "gate_freeze_propose", "gate_spec_done"]
