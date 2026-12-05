"""Host-side reaction to a DLP hit (Q49, R2).

The proxy cannot cut a flow already in transit, so a hit is only advisory to the
proxy stream: this supervisor drops the response (the addon does), persists a
signed ``BLOCKED`` result, rotates the holdout without touching lineage budget or
freeze identity, tears down the whole agent process tree through a host callback,
and alerts the operator with host, rule, fingerprint id and direction only. No content
ever enters the event log or the alert.

A ``kgram`` hit in a RESPONSE (provider to agent) is not a block: the model cannot leak
bytes it never received, and the request scan already guards the way in. ``warn`` records
it as a non-fatal event and nothing else. Every other hit stays fatal.
"""

from __future__ import annotations

import hashlib
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from cheeseless.app.holdout import rotate_holdout
from cheeseless.domain.dlp import DLP_DIRECTIONS
from cheeseless.domain.freeze import FrozenTask
from cheeseless.domain.result import Result, sign
from cheeseless.domain.status import Status
from cheeseless.ports.repository import Repository
from cheeseless.ports.store import Store

Alert = Callable[[str, str, str, str, str], None]

# Location is structural only (message index, role, block type) and never matched
# bytes. A tolerated request warning adds the count of distinct k-grams it matched
# (``kgrams=N``), still an integer; a request over the aggregate relay cap is
# ``relay kgrams=N`` (ADR 0029). Anything outside this shape is refused, not logged.
_LOCATION_PATTERN = re.compile(
    r"other|raw|key|top=[a-z_]{1,32}|block=[a-z_]{1,32}|relay kgrams=[0-9]{1,6}"
    r"|message=[0-9]{1,6} role=[a-z_]{1,16} block=[a-z_]{1,32}(?: kgrams=[0-9]{1,6})?"
)


@dataclass(frozen=True, slots=True)
class EgressBlock:
    host: str
    rule: str
    fingerprint_id: str
    direction: str = "request"
    location: str = "other"

    def __post_init__(self) -> None:
        for value in (self.host, self.rule, self.fingerprint_id):
            if not value or not value.isprintable() or len(value) > 128:
                raise ValueError("invalid egress block field")
        if self.direction not in DLP_DIRECTIONS:
            raise ValueError("invalid egress block direction")
        if _LOCATION_PATTERN.fullmatch(self.location) is None:
            raise ValueError("invalid egress block location")


def _stderr_alert(host: str, rule: str, fingerprint_id: str, direction: str, location: str) -> None:
    import sys

    sys.stderr.write(
        f"cheeseless: egress blocked host={host} rule={rule} fingerprint={fingerprint_id}"
        f" direction={direction} location={location}\n"
    )
    sys.stderr.flush()


class EgressSupervisor:
    """Idempotent, fail-closed handler for one DLP hit."""

    def __init__(
        self,
        *,
        store: Store,
        repo: Repository,
        worktree: Path,
        task_id: str,
        profile: str = "local",
        tool_version: str = "0.1.0",
        teardown: Callable[[], None] | None = None,
        alert: Alert | None = None,
    ) -> None:
        self._store = store
        self._repo = repo
        self._worktree = worktree
        self._task_id = task_id
        self._profile = profile
        self._tool_version = tool_version
        self._teardown = teardown or (lambda: None)
        self._alert = alert or _stderr_alert
        self._lock = threading.Lock()
        self._handled = False
        self._last: EgressBlock | None = None

    @property
    def handled(self) -> bool:
        return self._handled

    @property
    def last(self) -> EgressBlock | None:
        return self._last

    def warn(self, block: EgressBlock) -> None:
        """Record a non-fatal hit: one event line, no result, no rotation, no teardown."""
        self._store.log_event(
            self._task_id,
            "egress",
            f"dlp_warning direction={block.direction} host={block.host}"
            f" rule={block.rule} id={block.fingerprint_id} location={block.location}",
        )

    def block(self, block: EgressBlock) -> None:
        with self._lock:
            if self._handled:
                return
            self._handled = True
            self._last = block
        failure: Exception | None = None
        try:
            self._persist(block)
        except Exception as exc:  # noqa: BLE001 - teardown and alert must still run
            failure = exc
        try:
            rotate_holdout(self._store, self._task_id)
        except Exception as exc:  # noqa: BLE001
            failure = failure or exc
        try:
            self._store.log_event(
                self._task_id,
                "egress",
                f"dlp_blocked direction={block.direction} host={block.host}"
                f" rule={block.rule} id={block.fingerprint_id} location={block.location}",
            )
        except Exception as exc:  # noqa: BLE001
            failure = failure or exc
        try:
            self._teardown()
        except Exception as exc:  # noqa: BLE001
            failure = failure or exc
        try:
            self._alert(
                block.host, block.rule, block.fingerprint_id, block.direction, block.location
            )
        except Exception as exc:  # noqa: BLE001
            failure = failure or exc
        if failure is not None:
            raise failure

    def _persist(self, block: EgressBlock) -> None:
        frozen: FrozenTask
        try:
            frozen, _seed = self._store.load_task(self._task_id)
            baseline = frozen.baseline_commit
        except Exception:  # noqa: BLE001
            baseline = "0" * 40
        try:
            tree_hash = self._repo.snapshot(self._worktree)
        except Exception:  # noqa: BLE001
            tree_hash = baseline
        result = Result(
            task_id=self._task_id,
            tree_hash=tree_hash,
            baseline_digest=hashlib.sha256(baseline.encode()).hexdigest(),
            profile=self._profile,
            tool_version=self._tool_version,
            status=Status.BLOCKED,
            criteria=(),
        )
        signed = sign(result, self._store.hmac_key())
        self._store.save_result(
            signed, operator_cause=f"egress DLP hit direction={block.direction}"
        )


__all__ = ["EgressBlock", "EgressSupervisor"]
