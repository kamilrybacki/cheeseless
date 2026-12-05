"""``cheeseless gate-report``: verified criterion ids only, typed error on a bad HMAC."""

import io
import json
from pathlib import Path
from typing import Any

import pytest

from cheeseless.adapters.inbound.cli.gate_report import run_gate_report
from cheeseless.adapters.outbound.store.file_store import FileStore
from cheeseless.adapters.outbound.store.observe_store import ObserveStore
from cheeseless.domain.dev_session import DevPhase, DevState
from cheeseless.domain.result import CriterionResult, Result, sign
from cheeseless.domain.status import Status
from cheeseless.ports.store import StoreError
from tests.schema_check import violations

TASK = "a" * 64
UNVERIFIED_LINE = (
    '{"schema":"gate-report-v1","lineage":"demo","task":"'
    + TASK
    + '","verdict":"UNVERIFIED","at":null,"criteria":[]}'
)
SCHEMA: dict[str, Any] = json.loads(
    (Path(__file__).resolve().parents[3] / "docs" / "schemas" / "gate-report-v1.json").read_text()
)


def _result(status: Status, *criteria: CriterionResult) -> Result:
    return Result(TASK, "b" * 40, "c" * 64, "default", "0.1", status, criteria)


@pytest.fixture
def store(tmp_path: Path) -> FileStore:
    fs = FileStore(tmp_path / "state")
    fs.save_dev_state(
        DevState("demo", phase=DevPhase.IMPLEMENT, spec_digest="d" * 64, proposal_id=TASK)
    )
    return fs


def _observe(store: FileStore) -> ObserveStore:
    return ObserveStore(store.root)


def _run(port: Any, lineage: str = "demo") -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    code = run_gate_report(port, lineage, out=out, err=err)
    return code, out.getvalue(), err.getvalue()


def test_no_state_reports_none(tmp_path: Path) -> None:
    code, out, err = _run(ObserveStore(FileStore(tmp_path / "s").root), "ghost")
    assert (code, err) == (0, "")
    assert json.loads(out)["verdict"] == "NONE"
    assert json.loads(out)["criteria"] == []
    assert not violations(SCHEMA, json.loads(out))


def test_no_result_reports_none(store: FileStore) -> None:
    code, out, _ = _run(_observe(store))
    assert code == 0
    assert json.loads(out) == {
        "schema": "gate-report-v1",
        "lineage": "demo",
        "task": None,
        "verdict": "NONE",
        "at": None,
        "criteria": [],
    }


def test_verified_pass_lists_ids_with_pass(store: FileStore) -> None:
    result = sign(
        _result(
            Status.PASS, CriterionResult("c-1", Status.PASS), CriterionResult("c-2", Status.PASS)
        ),
        store.hmac_key(),
    )
    store.save_result(result, "")
    code, out, err = _run(_observe(store))
    report = json.loads(out)
    assert (code, err, out.count("\n")) == (0, "", 1)
    assert report["verdict"] == "PASS"
    assert report["task"] == TASK
    assert report["criteria"] == [
        {"id": "c-1", "result": "pass"},
        {"id": "c-2", "result": "pass"},
    ]
    assert report["at"] is not None
    assert not violations(SCHEMA, report)


def test_verified_fail_lists_mixed_criteria(store: FileStore) -> None:
    result = sign(
        _result(
            Status.FAIL, CriterionResult("c-1", Status.PASS), CriterionResult("c-2", Status.FAIL)
        ),
        store.hmac_key(),
    )
    store.save_result(result, "operator note that must never be shown")
    _, out, _ = _run(_observe(store))
    report = json.loads(out)
    assert report["verdict"] == "FAIL"
    assert [c["result"] for c in report["criteria"]] == ["pass", "fail"]
    assert "operator note" not in out


def test_blocked_result_reports_fail(store: FileStore) -> None:
    result = sign(_result(Status.BLOCKED, CriterionResult("c-1", Status.PASS)), store.hmac_key())
    store.save_result(result, "")
    _, out, _ = _run(_observe(store))
    assert json.loads(out)["verdict"] == "FAIL"


def test_tampered_result_is_unverifiable_and_never_shown_as_pass(store: FileStore) -> None:
    signed = sign(_result(Status.FAIL, CriterionResult("c-1", Status.FAIL)), store.hmac_key())
    store.save_result(signed, "")
    path = store.root / "results" / f"{TASK}.json"
    path.write_text(path.read_text().replace("FAIL", "PASS").replace("fail", "pass"))
    code, out, err = _run(_observe(store))
    assert (code, err) == (0, "")
    assert out.strip() == UNVERIFIED_LINE
    assert "pass" not in out.lower() and "c-1" not in out


def test_unsigned_result_is_unverifiable(store: FileStore) -> None:
    store.save_result(_result(Status.PASS, CriterionResult("c-1", Status.PASS)), "")
    code, out, err = _run(_observe(store))
    assert (code, out.strip(), err) == (0, UNVERIFIED_LINE, "")


def test_result_signed_with_another_key_is_unverifiable(store: FileStore) -> None:
    other = sign(_result(Status.PASS, CriterionResult("c-1", Status.PASS)), bytes(range(32)))
    store.save_result(other, "")
    code, out, err = _run(_observe(store))
    assert (code, out.strip(), err) == (0, UNVERIFIED_LINE, "")


def test_missing_key_is_unverifiable_and_not_created(store: FileStore) -> None:
    store.save_result(
        sign(_result(Status.PASS, CriterionResult("c-1", Status.PASS)), store.hmac_key()), ""
    )
    (store.root / "hmac.key").unlink()
    code, out, err = _run(_observe(store))
    assert (code, out.strip(), err) == (0, UNVERIFIED_LINE, "")
    assert not (store.root / "hmac.key").exists()


def test_corrupt_result_file_is_unverifiable(store: FileStore) -> None:
    (store.root / "results").mkdir(exist_ok=True)
    (store.root / "results" / f"{TASK}.json").write_text("{not json")
    code, out, err = _run(_observe(store))
    assert (code, out.strip(), err) == (0, UNVERIFIED_LINE, "")


class _Boom:
    def dev_state(self, lineage_id: str) -> None:
        raise StoreError("secret path /home/x/.config")


def test_unreadable_store_prints_fixed_error_only() -> None:
    code, out, err = _run(_Boom())
    assert (code, out) == (1, "")
    assert err.strip() == '{"error":"store_unreadable"}'


class _BrokenOut(io.StringIO):
    def write(self, text: str) -> int:
        raise BrokenPipeError


def test_closed_pipe_exits_zero(store: FileStore) -> None:
    code = run_gate_report(_observe(store), "demo", out=_BrokenOut(), err=io.StringIO())
    assert code == 0


def test_interrupt_exits_130() -> None:
    class _Int:
        def dev_state(self, lineage_id: str) -> None:
            raise KeyboardInterrupt

    assert _run(_Int())[0] == 130
