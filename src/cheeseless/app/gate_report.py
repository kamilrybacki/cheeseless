"""Read the latest gate result of a dev lineage and verify its HMAC before reporting it.

Only the closed ``gate-report-v1`` shape leaves this module: criterion ids and pass/fail.
A result that cannot be authenticated is never reported: it raises ``ResultUnverifiable``.
"""

from __future__ import annotations

from datetime import UTC, datetime

from cheeseless.domain import result as result_mod
from cheeseless.domain.errors import ErrorCode, GateError, gate_error
from cheeseless.domain.gate_report import GateReport, Verdict, from_result
from cheeseless.ports.gate_observe import GateObservation
from cheeseless.ports.store import StoreError

NONE_REPORT = GateReport(None, Verdict.NONE, None, ())


class ResultUnverifiable(Exception):  # noqa: N818 - carries the catalogue error
    """The stored result is missing its key, is corrupt, or fails HMAC verification."""

    def __init__(self) -> None:
        super().__init__("stored gate result could not be verified")
        self.error: GateError = gate_error(ErrorCode.RESULT_UNVERIFIABLE)


def read_gate_report(port: GateObservation, lineage: str) -> GateReport:
    """The verified latest gate verdict for ``lineage``; NONE when there is no result yet.

    BLOCKED and any other non-PASS result report as FAIL. Raises ``ResultUnverifiable``
    when a result exists but cannot be authenticated, and ``StoreError`` for a corrupt
    dev state.
    """
    state = port.dev_state(lineage)
    if state is None or state.proposal_id is None:
        return NONE_REPORT
    task_id = state.proposal_id
    try:
        stored = port.latest_result(task_id)
    except StoreError as exc:
        raise ResultUnverifiable from exc
    if stored is None:
        return NONE_REPORT
    key = port.read_hmac_key()
    if key is None or len(key) < result_mod.MIN_KEY_BYTES:
        raise ResultUnverifiable
    if stored.task_id != task_id or not result_mod.verify(stored, key):
        raise ResultUnverifiable
    return from_result(stored, _stamp(port.result_time(task_id)))


def _stamp(epoch: float | None) -> str | None:
    if epoch is None:
        return None
    try:
        return datetime.fromtimestamp(epoch, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OverflowError, OSError, ValueError):
        return None
