"""Ports of the bounded per-role event log (ADR 0031).

The CLI viewer gets only ``RoleLogReader``; the host-side tailer additionally gets
``RoleLogStore``. A reader has no write method at all.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from cheeseless.domain.role_log import Entry


class RoleLogReader(Protocol):
    def read(self, lineage: str, role: str) -> list[Entry] | None:
        """The stored entries (oldest first), or None when no log exists yet."""
        ...


class RoleLogStore(RoleLogReader, Protocol):
    def replace(self, lineage: str, role: str, entries: Sequence[Entry]) -> None:
        """Atomically replace the log with ``entries`` (already trimmed by the caller)."""
        ...
