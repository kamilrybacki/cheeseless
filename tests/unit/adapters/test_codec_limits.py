"""Stored tasks carry and re-read the limits they were bound to (ADR 0021)."""

import dataclasses
import json

import pytest

from cheeseless.adapters.outbound.store.codec import decode_task, encode_task
from cheeseless.domain.contract import canonical_contract_bytes
from cheeseless.domain.freeze import freeze_digest
from cheeseless.domain.limits import ContractLimits
from cheeseless.domain.task import Criterion, Task
from cheeseless.ports.store import StoreError
from tests.factories import ACCEPTANCE, BASELINE, frozen_task

SEED = bytes(range(32))


def _bound(limits: ContractLimits):  # type: ignore[no-untyped-def]
    base = frozen_task()
    long_text = "x" * 600
    criteria = (Criterion(base.contract.criteria[0].id, long_text), *base.contract.criteria[1:])
    contract = dataclasses.replace(base.contract, criteria=criteria, limits=limits)
    task_id = freeze_digest(BASELINE, ACCEPTANCE, canonical_contract_bytes(contract))
    return dataclasses.replace(
        base, contract=contract, task=Task(task_id, contract.lineage_id, criteria)
    )


def test_bound_limits_round_trip_and_admit_text_the_default_would_refuse() -> None:
    frozen = _bound(ContractLimits(description_chars=700))
    decoded, _ = decode_task(encode_task(frozen, SEED), frozen.task.task_id)
    assert decoded.contract.limits == ContractLimits(description_chars=700)
    assert decoded.task.task_id == frozen.task.task_id


def test_default_limits_add_nothing_to_the_stored_contract() -> None:
    data = json.loads(encode_task(frozen_task(), SEED))
    assert "limits" not in data["contract"]


@pytest.mark.parametrize(
    "bad", [{"description_chars": 0}, {"description_chars": True}, {"nope": 1}, [1], "x"]
)
def test_malformed_stored_limits_are_a_store_error(bad: object) -> None:
    frozen = _bound(ContractLimits(description_chars=700))
    data = json.loads(encode_task(frozen, SEED))
    data["contract"]["limits"] = bad
    with pytest.raises(StoreError):
        decode_task(json.dumps(data).encode(), frozen.task.task_id)


def test_limits_stripped_from_a_stored_task_change_the_digest() -> None:
    frozen = _bound(ContractLimits(description_chars=700))
    data = json.loads(encode_task(frozen, SEED))
    del data["contract"]["limits"]
    with pytest.raises(StoreError):
        decode_task(json.dumps(data).encode(), frozen.task.task_id)
