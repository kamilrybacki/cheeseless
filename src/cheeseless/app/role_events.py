"""Role event pipeline (ADR 0031): transcript records -> drafts -> log, and log replay.

``RoleTailer`` is the single writer of one role's log. It turns each new transcript record
into zero or more role-event-v1 lines (redacted and bounded by the domain), numbers them,
and keeps the log within its size bounds. Nothing raw is ever stored: a record the parser
cannot handle becomes an ``unknown_record`` status carrying only its kind and size.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Protocol

from cheeseless.domain import role_events as ev
from cheeseless.domain import role_log
from cheeseless.domain.role_log import Entry
from cheeseless.ports.role_log import RoleLogReader, RoleLogStore
from cheeseless.ports.transcript import Record, TranscriptSource

_log = logging.getLogger(__name__)
STOP_JOIN_SECONDS = 5.0

Parser = Callable[[str], list[ev.Draft]]


def _stamp(current: datetime) -> str:
    return current.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class RoleTailer:
    def __init__(
        self,
        source: TranscriptSource,
        parse: Parser,
        store: RoleLogStore,
        lineage: str,
        role: ev.Role,
        now: Callable[[], datetime],
        *,
        max_events: int = role_log.MAX_EVENTS,
        max_bytes: int = role_log.MAX_BYTES,
    ) -> None:
        self._source = source
        self._parse = parse
        self._store = store
        self._lineage = lineage
        self._role = role
        self._now = now
        self._max_events = max_events
        self._max_bytes = max_bytes
        self._entries: list[Entry] = store.read(lineage, role.value) or []
        self._seq = role_log.next_seq(self._entries) - 1

    def pump(self) -> int:
        """Ingest the records that arrived since the last call; return events appended."""
        return self._append([d for r in self._source.poll() for d in self._drafts(r)])

    def finish(self) -> None:
        """Final drain, then a closing status: ``exited``, or ``no_transcript`` if none was seen."""
        drafts = [d for r in self._source.poll() for d in self._drafts(r)]
        closing = "exited" if self._source.found else "no_transcript"
        drafts.append(ev.status(closing, ""))
        self._append(drafts)

    def _drafts(self, record: Record) -> list[ev.Draft]:
        if isinstance(record, int):
            return [ev.status("unknown_record", f"type=oversize size={record}")]
        try:
            return self._parse(record)
        except Exception:  # noqa: BLE001 - a parser bug must not stop the view or leak a message
            size = len(record.encode("utf-8", "replace"))
            return [ev.status("unknown_record", f"type=parse_error size={size}")]

    def _append(self, drafts: list[ev.Draft]) -> int:
        added: list[Entry] = []
        stamp = _stamp(self._now())
        for draft in drafts:
            seq = self._seq + 1
            line = ev.encode_event(draft, seq=seq, ts=draft.ts or stamp, role=self._role)
            self._seq = seq
            added.append(Entry(seq, line))
        if not added:
            return 0
        self._entries = role_log.trim(
            [*self._entries, *added], max_events=self._max_events, max_bytes=self._max_bytes
        )
        self._store.replace(self._lineage, self._role.value, self._entries)
        return len(added)


def replay(store: RoleLogReader, lineage: str, role: ev.Role, *, limit: int) -> list[Entry] | None:
    """The newest ``limit`` stored entries, or None when this role has no log yet."""
    entries = store.read(lineage, role.value)
    return None if entries is None else role_log.tail(entries, limit)


class _Pumpable(Protocol):
    def pump(self) -> int: ...

    def finish(self) -> None: ...


class TailRunner:
    """Runs a tailer on a daemon thread for the life of a session.

    A failing pump or finish never reaches the session: the host log is a view, and losing
    a poll must not break the work it shows. ``stop`` is idempotent and always ends with one
    final drain (``finish``), so it must run before the transcript's home is removed.
    """

    def __init__(
        self, tailer: _Pumpable, *, interval: float, join_timeout: float = STOP_JOIN_SECONDS
    ) -> None:
        self._tailer = tailer
        self._interval = interval
        self._join_timeout = join_timeout
        self._halt = threading.Event()
        self._thread: threading.Thread | None = None
        self._finished = False

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._loop, name="role-tailer", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._halt.set()
        if self._thread is not None:
            self._thread.join(self._join_timeout)
        if self._finished:
            return
        self._finished = True
        try:
            self._tailer.finish()
        except Exception:  # noqa: BLE001 - best effort; session cleanup must always run
            _log.warning("role tailer: closing drain failed")

    def _loop(self) -> None:
        while True:
            try:
                self._tailer.pump()
            except Exception:  # noqa: BLE001 - a failed poll is retried on the next tick
                _log.warning("role tailer: poll failed")
            if self._halt.wait(self._interval):
                return
