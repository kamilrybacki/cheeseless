"""ADR 0022: an operator cancels a reference attempt by compare-and-set."""

from pathlib import Path

import pytest

from cheeseless.adapters.outbound.store.file_store import FileStore
from cheeseless.app.dev_flow import DevTestsPhaseError, reference_ready
from cheeseless.app.reference_run import CancelRefused, cancel_reference
from cheeseless.domain.reference_attempt import (
    ReferenceAttempt,
    ReferenceMode,
    ReferenceState,
)

S = ReferenceState
SESSION = "0123456789abcdef0123456789abcdef"
DIGEST = "a" * 64
TREE = "b" * 40


def _attempt(attempt_id: str = "att-1", state: S = S.RUNNING, **over: object) -> ReferenceAttempt:
    fields: dict[str, object] = {
        "attempt_id": attempt_id,
        "session_id": SESSION,
        "generation": 0,
        "spec_digest": DIGEST,
        "mode": ReferenceMode.TUI,
        "attached": False,
        "state": state,
        "lineage_id": "toy",
    }
    return ReferenceAttempt(**{**fields, **over})  # type: ignore[arg-type]


@pytest.fixture
def store(tmp_path: Path) -> FileStore:
    return FileStore(tmp_path / "state")


def test_a_running_attempt_goes_to_cancelled(store: FileStore) -> None:
    store.save_reference_attempt(_attempt())
    cancelled = cancel_reference(store, "toy", None)
    assert cancelled.state is S.CANCELLED
    assert store.reference_attempt("att-1").state is S.CANCELLED  # type: ignore[union-attr]


@pytest.mark.parametrize("attempt_id", [None, "att-1"])
def test_a_stopping_attempt_is_refused_and_left_to_its_host(
    store: FileStore, attempt_id: str | None
) -> None:
    """The host owns the snapshot of a stopping attempt; a cancel cannot race it."""
    store.save_reference_attempt(_attempt(state=S.STOPPING))
    with pytest.raises(CancelRefused, match="stopping"):
        cancel_reference(store, "toy", attempt_id)
    assert store.reference_attempt("att-1").state is S.STOPPING  # type: ignore[union-attr]


def test_a_stale_record_with_a_dead_host_is_still_cancelled(store: FileStore) -> None:
    """No process is consulted: the record alone decides, so a dead host cannot block it."""
    store.save_reference_attempt(_attempt(pane_id="%4"))
    cancelled = cancel_reference(store, "toy", "att-1")
    assert cancelled.state is S.CANCELLED
    assert cancelled.pane_id == "%4"  # recorded, never closed here: the id may be reused
    assert store.reference_attempt("att-1").state is S.CANCELLED  # type: ignore[union-attr]


@pytest.mark.parametrize("state", [S.DONE, S.FAILED, S.CANCELLED])
def test_a_terminal_attempt_is_refused_with_its_state(store: FileStore, state: S) -> None:
    store.save_reference_attempt(_attempt(state=state))
    with pytest.raises(CancelRefused, match=f"already {state.value}"):
        cancel_reference(store, "toy", "att-1")
    assert store.reference_attempt("att-1").state is state  # type: ignore[union-attr]


def test_no_live_attempt_for_the_lineage_is_refused(store: FileStore) -> None:
    store.save_reference_attempt(_attempt(state=S.DONE))
    with pytest.raises(CancelRefused, match="no running reference attempt"):
        cancel_reference(store, "toy", None)


def test_an_attempt_of_another_lineage_is_refused_and_untouched(store: FileStore) -> None:
    store.save_reference_attempt(_attempt(lineage_id="other"))
    with pytest.raises(CancelRefused, match="no reference attempt"):
        cancel_reference(store, "toy", "att-1")
    assert store.reference_attempt("att-1").state is S.RUNNING  # type: ignore[union-attr]


def test_two_live_attempts_need_an_explicit_id(store: FileStore) -> None:
    store.save_reference_attempt(_attempt("att-1"))
    store.save_reference_attempt(_attempt("att-2"))
    with pytest.raises(CancelRefused, match="--attempt"):
        cancel_reference(store, "toy", None)


def test_a_lost_race_to_a_terminal_state_is_reported_not_overwritten(store: FileStore) -> None:
    store.save_reference_attempt(_attempt())

    from cheeseless.app.reference_run import fail_attempt  # noqa: PLC0415

    fail_attempt(store, store.reference_attempt("att-1"))  # type: ignore[arg-type]
    with pytest.raises(CancelRefused, match="already failed"):
        cancel_reference(store, "toy", "att-1")


def test_only_the_reference_record_changes(store: FileStore) -> None:
    store.save_reference_attempt(_attempt("att-1"))
    store.save_reference_attempt(_attempt("att-2", state=S.DONE, result_tree=TREE))
    cancel_reference(store, "toy", "att-1")
    other = store.reference_attempt("att-2")
    assert other is not None and other.state is S.DONE and other.result_tree == TREE


def test_a_new_attempt_for_the_same_spec_is_allowed_after_a_cancel(store: FileStore) -> None:
    from cheeseless.app.reference_run import reap_attempts  # noqa: PLC0415

    store.save_reference_attempt(_attempt("att-1"))
    cancel_reference(store, "toy", None)
    assert reap_attempts(store, "toy", lambda pane: None) == ()  # nothing live left to reap
    store.save_reference_attempt(_attempt("att-2"))  # same lineage and digest: no collision
    assert store.reference_attempt("att-2").state is S.RUNNING  # type: ignore[union-attr]


@pytest.mark.parametrize(("first", "second"), [("att-a", "att-z"), ("att-z", "att-a")])
def test_a_done_attempt_wins_over_a_cancelled_one_whatever_the_id_order(
    store: FileStore, first: str, second: str
) -> None:
    store.save_reference_attempt(_attempt(first, state=S.CANCELLED))
    store.save_reference_attempt(_attempt(second, state=S.DONE, result_tree=TREE))
    assert reference_ready(store, "toy", DIGEST) is True


def test_a_cancelled_attempt_alone_is_not_a_pass(store: FileStore) -> None:
    store.save_reference_attempt(_attempt(state=S.CANCELLED))
    with pytest.raises(DevTestsPhaseError, match="cancelled"):
        reference_ready(store, "toy", DIGEST)
