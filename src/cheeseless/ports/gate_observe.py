"""Read-only port for ``gate-report``. It has no write methods and never creates a key."""

from __future__ import annotations

from typing import Protocol

from cheeseless.domain.dev_session import DevState
from cheeseless.domain.result import Result


class GateObservation(Protocol):
    """Everything the gate-report use case may read, and nothing it may change."""

    def dev_state(self, lineage_id: str) -> DevState | None: ...

    def latest_result(self, task_id: str) -> Result | None: ...

    def read_hmac_key(self) -> bytes | None:
        """The store's HMAC key, or None when absent. Never creates one."""
        ...

    def result_time(self, task_id: str) -> float | None:
        """Epoch seconds of the newest stored result line, or None when unknown."""
        ...
