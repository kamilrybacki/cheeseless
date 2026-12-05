"""ObserveStore's gate-report reads: read-only, never creating a key or a result."""

import json
from pathlib import Path

import pytest

from cheeseless.adapters.outbound.store.file_store import FileStore
from cheeseless.adapters.outbound.store.observe_store import ObserveStore
from cheeseless.domain.result import CriterionResult, Result, sign
from cheeseless.domain.status import Status
from cheeseless.ports.store import StoreError

TASK = "a" * 64


def _signed(fs: FileStore) -> Result:
    result = Result(
        TASK,
        "b" * 40,
        "c" * 64,
        "default",
        "0.1",
        Status.PASS,
        (CriterionResult("c-1", Status.PASS),),
    )
    return sign(result, fs.hmac_key())


def test_an_empty_store_reads_as_nothing_and_stays_empty(tmp_path: Path) -> None:
    store = ObserveStore(tmp_path / "state")
    assert store.latest_result(TASK) is None
    assert store.read_hmac_key() is None
    assert store.result_time(TASK) is None
    assert not (tmp_path / "state").exists()


def test_reads_back_what_the_write_store_saved(tmp_path: Path) -> None:
    fs = FileStore(tmp_path / "state")
    saved = _signed(fs)
    fs.save_result(saved, "")
    observe = ObserveStore(fs.root)
    assert observe.latest_result(TASK) == saved
    assert observe.read_hmac_key() == fs.hmac_key()
    assert observe.result_time(TASK) is not None


def test_a_corrupt_result_raises_store_error(tmp_path: Path) -> None:
    (tmp_path / "results").mkdir()
    (tmp_path / "results" / f"{TASK}.json").write_text("{nope")
    with pytest.raises(StoreError):
        ObserveStore(tmp_path).latest_result(TASK)


def test_a_bad_task_id_is_rejected(tmp_path: Path) -> None:
    with pytest.raises((StoreError, ValueError)):
        ObserveStore(tmp_path).latest_result("../x")


@pytest.mark.parametrize(
    "line", [b"", b"not json", b'{"time": "x"}', b'{"time": true}', b"[1]", b'{"time": 5}']
)
def test_result_time_is_defensive(tmp_path: Path, line: bytes) -> None:
    (tmp_path / "results").mkdir()
    (tmp_path / "results" / f"{TASK}.jsonl").write_bytes(line + b"\n")
    got = ObserveStore(tmp_path).result_time(TASK)
    assert got == (5.0 if line == b'{"time": 5}' else None)


def test_result_time_uses_the_newest_line(tmp_path: Path) -> None:
    (tmp_path / "results").mkdir()
    lines = [json.dumps({"time": t}) for t in (1, 2, 3)]
    (tmp_path / "results" / f"{TASK}.jsonl").write_text("\n".join(lines) + "\n")
    assert ObserveStore(tmp_path).result_time(TASK) == 3.0
