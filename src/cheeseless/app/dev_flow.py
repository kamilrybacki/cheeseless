"""The ``cheeseless dev`` host loop: preconditions and phase handover (ADR 0013).

The orchestrator owns no trust decision of its own. It sequences the moves the domain
already allows or forbids (:mod:`cheeseless.domain.dev_session`), and refuses before
anything is staged. Every function here runs on the host; an agent cannot reach one, and
the values it returns are the arguments the host then hands to ``host_session``.

ADR 0013 keeps the phase changes and the freeze a host decision, so this module never
asks an agent what to do next: it reads the stored phase and says who runs next.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from cheeseless.domain.authoring import AuthoringState, Proposal
from cheeseless.domain.dev_session import DevPhase, DevSessionError, DevState, resume_target
from cheeseless.domain.reference_attempt import ReferenceState
from cheeseless.domain.result import Result
from cheeseless.domain.status import Status
from cheeseless.ports.dev_session import DevSessionStore
from cheeseless.ports.reference_attempt import ReferenceAttemptStore
from cheeseless.ports.store import StoreError

CREDENTIAL_VAR = "CLAUDE_CODE_OAUTH_TOKEN"
CREDENTIAL_HINT = "claude setup-token"


class DevFlowError(Exception):
    """A precondition of the dev loop does not hold; nothing has been staged."""


class DevTestsPhaseError(DevFlowError):
    """The tests phase cannot close yet; the message says which check failed."""


def require_clean_tree(is_clean: Callable[[], bool] | bool) -> None:
    """Refuse a dirty working tree (ADR 0013: clean tree only).

    ``is_clean`` is a callable or a bool so this layer stays free of git I/O: the caller
    passes ``ctx.repo.is_clean`` or a boolean. The parameter names the *positive* fact,
    because a ``dirty`` flag read through ``not`` is a sign error waiting to happen: the
    first draft of the E2E asserted a clean repo was refused.
    """
    clean = is_clean() if callable(is_clean) else is_clean
    if not clean:
        raise DevFlowError("the working tree is not clean: commit or stash before `cheeseless dev`")


def require_credential(name: str, value: str | None) -> str:
    """A credential a launcher declared in ``credential_env``: the value, or a refusal.

    Only the variable NAME ever appears in a message. The value is returned untouched and
    is refused if it has an embedded control character, as for the author's token.
    """
    if value is None or not value.strip():
        raise DevFlowError(f"{name} is not set: export it before launching")
    if any(character < " " or character == "\x7f" for character in value):
        raise DevFlowError(f"{name} contains a control character: re-export a clean one")
    return value


def require_token(value: str | None) -> str:
    """The author's own credential, from the environment only (ADR 0013).

    A credentials file in the repo is never read. The message names the command that
    produces a token, and the token itself is never echoed. Surrounding whitespace is
    stripped for the emptiness check but the value is returned untouched; an embedded
    control character is refused, because it would be forwarded into a sandbox env where
    a NUL truncates the value or makes the exec fail, and it is never part of a token.
    """
    if value is None or not value.strip():
        raise DevFlowError(
            f"{CREDENTIAL_VAR} is not set: run `{CREDENTIAL_HINT}` and export it "
            "before `cheeseless dev`"
        )
    if any(character < " " or character == "\x7f" for character in value):
        raise DevFlowError(f"{CREDENTIAL_VAR} contains a control character: re-export a clean one")
    return value


@dataclass(frozen=True, slots=True)
class PhaseStart:
    """What the host needs to launch the next session of a dev lineage.

    ``dev_lineage`` is set only for an author session (that flag is what gives the agent
    ``spec_done``); ``reference`` asks the host to run a reference attempt first, because
    the tests phase cannot close without one.
    """

    role: str
    dev_lineage: str | None
    session: str | None
    spec_digest: str | None
    reference: bool
    generation: str = ""


def start_phase(store: DevSessionStore, lineage_id: str) -> PhaseStart:
    """Who runs next for ``lineage_id``, from the stored phase alone.

    Refuses a terminal, blocked or disputed phase with the reason the domain recorded.
    """
    state = store.dev_state(lineage_id)
    if state is None:
        raise DevFlowError(f"no dev session is open for {lineage_id}")
    try:
        target = resume_target(state)
    except DevSessionError as exc:
        raise DevFlowError(str(exc)) from exc
    author = target.role == "author"
    return PhaseStart(
        role=target.role,
        dev_lineage=lineage_id if author else None,
        session=target.session,
        spec_digest=state.spec_digest,
        # A reference attempt belongs to the tests phase only: the spec phase has no
        # digest yet, and the implement phase must not see the reference at all.
        reference=state.phase is DevPhase.TESTS,
        generation=state.generation,
    )


class FreezeRecords(DevSessionStore, Protocol):
    """The trusted records ``adopt_freeze`` reads: dev, authoring and the active task."""

    def active_task_id(self) -> str | None: ...

    def has_task(self, task_id: str) -> bool: ...

    def load_proposal(self, proposal_id: str) -> Proposal | None: ...

    def authoring_state(self, lineage_id: str, spec_digest: str) -> AuthoringState: ...


def adopt_freeze(
    store: FreezeRecords, lineage_id: str, *, state: DevState | None = None
) -> DevState:
    """Move a tests-phase dev session to implement once its freeze was approved.

    The freeze is approved on the authoring side (``freeze --approve``, ADR 0009), which
    never touches the dev session; without this the dev loop could not leave the tests
    phase. Adoption needs every trusted record to agree: the authoring lifecycle of
    ``lineage_id`` is frozen for the dev spec digest, and the active task is the published
    proposal of this lineage and spec. Anything else returns the stored state unchanged,
    so calling it on every start is safe. A freeze that a re-freeze or an upheld dispute
    sent back to the author is retired and never adopted again.
    """
    if state is None:
        state = store.dev_state(lineage_id)
    if state is None:
        raise DevFlowError(f"no dev session is open for {lineage_id}")
    if state.phase is not DevPhase.TESTS or state.spec_digest is None:
        return state
    try:
        task_id = _approved_task(store, lineage_id, state.spec_digest)
    except StoreError as exc:
        raise DevFlowError(f"could not read the freeze records: {exc}") from exc
    if task_id is None or task_id == state.retired_proposal:
        return state
    try:
        adopted = state.proposed(task_id).frozen(task_id)
    except DevSessionError as exc:
        raise DevFlowError(str(exc)) from exc
    return store.save_dev_state(adopted)


_NO_DIGEST = "0" * 64


def author_tree_open(store: FreezeRecords, lineage_id: str, generation: str) -> bool:
    """True only while this session generation of ``lineage_id`` is authoring, unsealed.

    The gate for saving or restoring the author's uncommitted tree. It reads only this
    lineage's own records, never the repo-wide active task, and answers False on any doubt:
    another generation, another phase, a sealed or frozen lifecycle, or a read error.
    """
    try:
        state = store.dev_state(lineage_id)
        if state is None or not generation or state.generation != generation:
            return False
        if state.phase not in (DevPhase.SPEC, DevPhase.TESTS):
            return False
        # The lineage's own seal decides, whatever the dev phase says: freeze approval can
        # seal it before the dev state moves. With no digest yet a stand-in is used; a sealed
        # lineage refuses a different digest (a StoreError, so False), an open one does not.
        digest = state.spec_digest or _NO_DIGEST
        if not store.authoring_state(lineage_id, digest).sealed:
            return True
        return state.spec_digest is not None and _sealed_by_retired(store, lineage_id, state)
    except (StoreError, DevSessionError, ValueError, OSError):
        return False


def _sealed_by_retired(store: FreezeRecords, lineage_id: str, state: DevState) -> bool:
    """A sealed lifecycle belongs to the freeze the author was sent back from, not a new one."""
    if state.proposal_id is not None or state.retired_proposal is None:
        return False
    retired = store.load_proposal(state.retired_proposal)
    return (
        retired is not None
        and retired.lineage_id == lineage_id
        and retired.spec_digest == state.spec_digest
    )


def _approved_task(store: FreezeRecords, lineage_id: str, spec_digest: str) -> str | None:
    """The active task, if it is this lineage's proposal for ``spec_digest`` and frozen."""
    task_id = store.active_task_id()
    if task_id is None or not store.has_task(task_id):
        return None
    proposal = store.load_proposal(task_id)
    if proposal is None or proposal.lineage_id != lineage_id:
        return None
    if proposal.spec_digest != spec_digest:
        return None
    if not store.authoring_state(lineage_id, spec_digest).closed:
        return None
    return task_id


def reference_ready(store: ReferenceAttemptStore, lineage_id: str, spec_digest: str) -> bool:
    """True when the tests phase of ``lineage_id`` may close for ``spec_digest``.

    The reference attempt for *this* spec must be ``done`` and carry a snapshot: a
    ``running``, ``failed`` or ``cancelled`` attempt is not a pass, and a ``done`` attempt
    of another digest is stale. Read-only: it never writes, so calling it cannot move an
    attempt or bind a snapshot.

    A crosscheck is required as well and is checked by ``author_crosscheck`` and
    ``_crosscheck_problem`` at freeze time; this predicate answers only the reference half.
    """
    attempts = [
        attempt
        for attempt in store.reference_attempts(lineage_id)
        if attempt.spec_digest == spec_digest
    ]
    if not attempts:
        seen = store.reference_attempts(lineage_id)
        if seen:
            raise DevTestsPhaseError(
                "the reference is stale: it ran for another spec, run it again"
            )
        raise DevTestsPhaseError("no reference has run for this spec yet")
    # Attempt ids are random, so list order says nothing: a done snapshot beats a cancelled
    # or failed attempt that happens to sort after it (ADR 0022).
    done = [a for a in attempts if a.state is ReferenceState.DONE and a.result_tree is not None]
    attempt = done[-1] if done else attempts[-1]
    if attempt.state is not ReferenceState.DONE:
        raise DevTestsPhaseError(
            f"the reference is {attempt.state.value}: it must be done before the tests close"
        )
    if attempt.result_tree is None:
        raise DevTestsPhaseError("the reference is done but has no snapshot bound to it")
    return True


def next_after_result(state: DevState, result: Result) -> DevState:
    """The dev move a gate verdict means. Reads the verdict; never charges a pool.

    The verdict is the verifier's decision: PASS ends the phase, FAIL spends one of the
    holdout attempts. Accounting a run against a budget belongs to ``gate_run``, so this
    asks no store and no pool.
    """
    if state.phase is not DevPhase.IMPLEMENT:
        raise DevFlowError(
            f"a gate result only applies to the implement phase, not {state.phase.value}"
        )
    try:
        if result.status is Status.PASS:
            return state.passed()
        return state.holdout_failed()
    except DevSessionError as exc:
        raise DevFlowError(str(exc)) from exc


__all__ = [
    "CREDENTIAL_HINT",
    "CREDENTIAL_VAR",
    "DevFlowError",
    "PhaseStart",
    "DevTestsPhaseError",
    "require_clean_tree",
    "next_after_result",
    "require_credential",
    "require_token",
    "start_phase",
    "reference_ready",
]
