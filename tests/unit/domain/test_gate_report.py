"""gate-report-v1: verdict and criterion ids only, never failure text."""

import json

import pytest

from cheeseless.domain.gate_report import encode_gate_report, from_result, none_report
from cheeseless.domain.result import CriterionResult, Result
from cheeseless.domain.status import Status

TASK = "a" * 64
OID = "b" * 40


def _result(status: Status, *criteria: CriterionResult) -> Result:
    return Result(TASK, OID, "c" * 64, "default", "0.1", status, criteria)


def test_none_report_exact_line() -> None:
    assert none_report("demo") == (
        '{"schema":"gate-report-v1","lineage":"demo","task":null,'
        '"verdict":"NONE","at":null,"criteria":[]}'
    )


def test_pass_report() -> None:
    result = _result(Status.PASS, CriterionResult("c-1", Status.PASS))
    line = encode_gate_report("demo", from_result(result, "2026-12-05T10:00:00Z"))
    assert json.loads(line) == {
        "schema": "gate-report-v1",
        "lineage": "demo",
        "task": TASK,
        "verdict": "PASS",
        "at": "2026-12-05T10:00:00Z",
        "criteria": [{"id": "c-1", "result": "pass"}],
    }


def test_fail_report_keeps_order() -> None:
    result = _result(
        Status.FAIL, CriterionResult("b", Status.PASS), CriterionResult("a", Status.FAIL)
    )
    parsed = json.loads(encode_gate_report("demo", from_result(result, None)))
    assert parsed["verdict"] == "FAIL"
    assert parsed["at"] is None
    assert parsed["criteria"] == [
        {"id": "b", "result": "pass"},
        {"id": "a", "result": "fail"},
    ]


def test_blocked_is_reported_as_fail() -> None:
    result = _result(Status.BLOCKED, CriterionResult("a", Status.PASS))
    assert json.loads(encode_gate_report("demo", from_result(result, None)))["verdict"] == "FAIL"


def test_output_is_one_compact_line_with_only_allowed_keys() -> None:
    result = _result(Status.FAIL, CriterionResult("a", Status.FAIL))
    line = encode_gate_report("demo", from_result(result, None))
    assert "\n" not in line
    parsed = json.loads(line)
    assert set(parsed) == {"schema", "lineage", "task", "verdict", "at", "criteria"}
    assert set(parsed["criteria"][0]) == {"id", "result"}


def test_bad_timestamp_is_refused() -> None:
    result = _result(Status.PASS, CriterionResult("a", Status.PASS))
    with pytest.raises(ValueError, match="at"):
        from_result(result, "yesterday")


def test_bad_lineage_is_refused() -> None:
    with pytest.raises(ValueError):
        none_report("bad lineage!")
