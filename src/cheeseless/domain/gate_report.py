"""gate-report-v1: the latest gate verdict as criterion ids and pass/fail only.

Pure domain. No failure text, detail, stderr or test content can reach this view: the
shape is closed to ``(task, verdict, at, [(criterion id, pass|fail)])``. A BLOCKED
result is reported as FAIL, a missing result as NONE and a result that cannot be
authenticated as UNVERIFIED (no criteria, no timestamp).
"""

import json
from dataclasses import dataclass
from enum import StrEnum

from cheeseless.domain.ids import lineage_id
from cheeseless.domain.result import Result
from cheeseless.domain.role_events import valid_ts
from cheeseless.domain.status import Status

SCHEMA = "gate-report-v1"


class Verdict(StrEnum):
    PASS = "PASS"  # noqa: S105 - a verdict, not a credential
    FAIL = "FAIL"
    NONE = "NONE"
    UNVERIFIED = "UNVERIFIED"


@dataclass(frozen=True, slots=True)
class GateReport:
    task: str | None
    verdict: Verdict
    at: str | None
    criteria: tuple[tuple[str, str], ...]


def from_result(result: Result, at: str | None) -> GateReport:
    if at is not None and not valid_ts(at):
        raise ValueError("at must be an ISO 8601 timestamp or null")
    verdict = Verdict.PASS if result.status is Status.PASS else Verdict.FAIL
    criteria = tuple(
        (c.criterion_id, "pass" if c.status is Status.PASS else "fail") for c in result.criteria
    )
    return GateReport(result.task_id, verdict, at, criteria)


def none_report(lineage: str) -> str:
    return encode_gate_report(lineage, GateReport(None, Verdict.NONE, None, ()))


def encode_gate_report(lineage: str, report: GateReport) -> str:
    payload = {
        "schema": SCHEMA,
        "lineage": lineage_id(lineage),
        "task": report.task,
        "verdict": report.verdict.value,
        "at": report.at,
        "criteria": [{"id": cid, "result": res} for cid, res in report.criteria],
    }
    return json.dumps(payload, separators=(",", ":"))
