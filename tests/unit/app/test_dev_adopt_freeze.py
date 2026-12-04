"""A dev session adopts the freeze the authoring lifecycle approved (ADR 0009, ADR 0013).

The freeze is approved on the authoring side (`freeze --approve`), which knows nothing of
the dev session. Without adoption the dev session would stay in the tests phase forever:
the implementer could never be started by `cheeseless dev`. Adoption happens only when
every record agrees: the authoring lifecycle is frozen for the dev spec, and the active
task is the published proposal of this lineage and spec.
"""

from pathlib import Path

import pytest

from cheeseless.adapters.outbound.store.file_store import FileStore
from cheeseless.app.dev_flow import DevFlowError, adopt_freeze, start_phase
from cheeseless.app.dev_session import open_session
from cheeseless.domain.authoring import AuthoringState, Proposal
from cheeseless.domain.dev_session import DevPhase
from tests.factories import ACCEPTANCE, BASELINE, frozen_task

LINEAGE = "demo"
SPEC = "1" * 64
OTHER_SPEC = "2" * 64
AUTHOR = "0b7d4c1e-2f3a-4b5c-8d9e-0f1a2b3c4d5e"


@pytest.fixture
def store(tmp_path: Path) -> FileStore:
    return FileStore(tmp_path / "state")


def _tests_phase(store: FileStore, spec: str = SPEC) -> None:
    state = open_session(store, LINEAGE, resume=False)[0]
    store.save_dev_state(state.author_started(AUTHOR).spec_done(spec))


def _publish(store: FileStore, lineage: str = LINEAGE, spec: str = SPEC) -> str:
    task = frozen_task(lineage)
    tid = task.task.task_id
    store.save_task(task, b"s" * 32)
    store.set_active(tid)
    store.save_proposal(Proposal(tid, lineage, BASELINE, ACCEPTANCE, spec))
    return tid


def _authoring(store: FileStore, *, freeze: bool, spec: str = SPEC) -> None:
    state = store.save_authoring_state(AuthoringState(LINEAGE, spec).proposed())
    if freeze:
        state = store.save_authoring_state(state.approving())
        store.save_authoring_state(state.frozen())


def test_an_approved_freeze_moves_the_dev_session_to_implement(store: FileStore) -> None:
    _tests_phase(store)
    tid = _publish(store)
    _authoring(store, freeze=True)

    adopted = adopt_freeze(store, LINEAGE)

    assert adopted.phase is DevPhase.IMPLEMENT
    assert adopted.proposal_id == tid
    stored = store.dev_state(LINEAGE)
    assert stored is not None and stored.phase is DevPhase.IMPLEMENT
    start = start_phase(store, LINEAGE)
    assert start.role == "implementer"
    assert start.reference is False


def test_adoption_is_idempotent(store: FileStore) -> None:
    _tests_phase(store)
    _publish(store)
    _authoring(store, freeze=True)
    first = adopt_freeze(store, LINEAGE)

    again = adopt_freeze(store, LINEAGE)

    assert again == first


def test_a_proposal_not_yet_approved_is_not_adopted(store: FileStore) -> None:
    _tests_phase(store)
    _publish(store)
    _authoring(store, freeze=False)

    assert adopt_freeze(store, LINEAGE).phase is DevPhase.TESTS


def test_without_an_active_task_nothing_is_adopted(store: FileStore) -> None:
    _tests_phase(store)
    _authoring(store, freeze=True)

    assert adopt_freeze(store, LINEAGE).phase is DevPhase.TESTS


def test_another_lineages_task_is_not_adopted(store: FileStore) -> None:
    _tests_phase(store)
    _publish(store, lineage="other")
    _authoring(store, freeze=True)

    assert adopt_freeze(store, LINEAGE).phase is DevPhase.TESTS


def test_a_freeze_of_another_spec_is_not_adopted(store: FileStore) -> None:
    _tests_phase(store)
    _publish(store, spec=OTHER_SPEC)
    _authoring(store, freeze=True, spec=OTHER_SPEC)

    assert adopt_freeze(store, LINEAGE).phase is DevPhase.TESTS


def test_the_spec_phase_is_left_alone(store: FileStore) -> None:
    open_session(store, LINEAGE, resume=False)
    _publish(store)
    _authoring(store, freeze=True)

    assert adopt_freeze(store, LINEAGE).phase is DevPhase.SPEC


def test_a_freeze_retired_by_a_refreeze_is_not_adopted_again(store: FileStore) -> None:
    _tests_phase(store)
    _publish(store)
    _authoring(store, freeze=True)
    state = adopt_freeze(store, LINEAGE)
    for _ in range(3):
        state = state.holdout_failed()
    store.save_dev_state(state.refreeze())

    again = adopt_freeze(store, LINEAGE)

    assert again.phase is DevPhase.TESTS
    assert again.proposal_id is None


def test_a_corrupt_record_is_a_dev_flow_error(store: FileStore) -> None:
    _tests_phase(store)
    _publish(store)
    _authoring(store, freeze=True)
    (store._root / "authoring" / f"state-{LINEAGE}.json").write_text("{", encoding="utf-8")

    with pytest.raises(DevFlowError):
        adopt_freeze(store, LINEAGE)
