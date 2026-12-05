"""Read the latest gate result of a dev lineage and verify its HMAC before reporting it.

Only the closed ``gate-report-v1`` shape leaves this module: criterion ids and pass/fail.
A result that cannot be authenticated is never reported: it yields an UNVERIFIED report
with no criteria and no timestamp.
"""

from __future__ import annotations

from datetime import UTC, datetime

from cheeseless.domain import result as result_mod
from cheeseless.domain.gate_report import GateReport, Verdict, from_result
from cheeseless.ports.gate_observe import GateObservation
from cheeseless.ports.store import StoreError

NONE_REPORT = GateReport(None, Verdict.NONE, None, ())


def read_gate_report(port: GateObservation, lineage: str) -> GateReport:
    """The verified latest gate verdict for ``lineage``; NONE when there is no result yet.

    BLOCKED and any other non-PASS result report as FAIL. A result that exists but cannot
    be authenticated (corrupt, no or short key, other task, bad HMAC) reports UNVERIFIED.
    Raises ``StoreError`` for a corrupt dev state.
    """
    state = port.dev_state(lineage)
    if state is None or state.proposal_id is None:
        return NONE_REPORT
    task_id = state.proposal_id
    try:
        stored = port.latest_result(task_id)
    except StoreError:
        return _unverified(task_id)
    if stored is None:
        return NONE_REPORT
    key = port.read_hmac_key()
    if key is None or len(key) < result_mod.MIN_KEY_BYTES:
        return _unverified(task_id)
    if stored.task_id != task_id or not result_mod.verify(stored, key):
        return _unverified(task_id)
    return from_result(stored, _stamp(port.result_time(task_id)))


def _unverified(task_id: str) -> GateReport:
    return GateReport(task_id, Verdict.UNVERIFIED, None, ())


def _stamp(epoch: float | None) -> str | None:
    if epoch is None:
        return None
    try:
        return datetime.fromtimestamp(epoch, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OverflowError, OSError, ValueError):
        return None
