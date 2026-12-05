"""Read-only view of the trusted store for the dev-events observer.

It never creates, locks, repairs or writes anything: a missing store reads as empty and
a corrupt one raises ``StoreError``. It builds on the read-only mixins, so no write method
exists on it at runtime.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cheeseless.adapters.outbound.store import _fs, codec
from cheeseless.adapters.outbound.store.dev_store import DevReadMixin
from cheeseless.adapters.outbound.store.reference_store import ReferenceReadMixin
from cheeseless.domain import ids
from cheeseless.domain.dev_lineages import LineageStamp
from cheeseless.domain.dispute import DisputeCode, DisputeRecord, DisputeStatus
from cheeseless.domain.result import Result
from cheeseless.ports.store import StoreError


class ObserveStore(DevReadMixin, ReferenceReadMixin):
    """Satisfies the ``LineageListing`` port. Constructing it touches nothing on disk."""

    def __init__(self, root: Path) -> None:
        self._root = root

    def lineage_stamps(self) -> tuple[LineageStamp, ...]:
        """Every lineage with a state file, at its newest state or reference-attempt mtime."""
        attempts = self._reference_lineage_mtimes()
        return tuple(
            LineageStamp(lineage, _utc(max(stamp, attempts.get(lineage, stamp))))
            for lineage, stamp in sorted(self._dev_lineage_mtimes().items())
        )

    def disputes(self) -> tuple[DisputeRecord, ...]:
        raw = self._read_disputes().get("records", [])
        if not isinstance(raw, list):
            raise StoreError("dispute records are invalid")
        try:
            return tuple(_dispute(row) for row in raw)
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise StoreError("dispute records are invalid") from exc

    def latest_result(self, task_id: str) -> Result | None:
        """The stored result of ``task_id``, undecoded by any trust: the caller verifies it."""
        raw = _fs.read_bytes(self._root / "results" / f"{_task_id(task_id)}.json")
        return None if raw is None else codec.decode_result(raw)

    def read_hmac_key(self) -> bytes | None:
        """The HMAC key, or None when absent. Unlike the write store it never creates one."""
        return _fs.read_bytes(self._root / "hmac.key")

    def result_time(self, task_id: str) -> float | None:
        """Epoch seconds of the newest line of the task's result log, or None if unreadable.

        The time is informational: it sits outside the result's HMAC.
        """
        raw = _fs.read_bytes(self._root / "results" / f"{_task_id(task_id)}.jsonl")
        if not raw:
            return None
        last = raw.rstrip(b"\n").rsplit(b"\n", 1)[-1]
        try:
            value = json.loads(last).get("time")
        except (ValueError, AttributeError):
            return None
        if isinstance(value, bool) or not isinstance(value, int | float):
            return None
        return float(value)

    def _read_disputes(self) -> dict[str, Any]:
        raw = _fs.read_bytes(self._root / "disputes.json")
        if raw is None:
            return {}
        data = codec.loads(raw, "disputes")
        if not isinstance(data, dict):
            raise StoreError("dispute records are invalid")
        return data


def _task_id(value: str) -> str:
    try:
        return ids.sha256_hex(value, "task id")
    except ValueError as exc:
        raise StoreError(f"invalid task id: {exc}") from exc


def _utc(nanoseconds: int) -> datetime:
    return datetime.fromtimestamp(nanoseconds // 10**9, tz=UTC)


def _dispute(row: dict[str, Any]) -> DisputeRecord:
    return DisputeRecord(
        dispute_id=str(row["dispute_id"]),
        task_id=str(row["task_id"]),
        lineage_id=str(row["lineage_id"]),
        criterion_id=str(row["criterion_id"]),
        code=DisputeCode(row["code"]),
        note=str(row["note"]),
        status=DisputeStatus(row["status"]),
        resolved_by=str(row.get("resolved_by", "")),
    )
