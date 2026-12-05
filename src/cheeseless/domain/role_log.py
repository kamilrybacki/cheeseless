"""Pure rules of the bounded per-role event log (ADR 0031).

The log holds already-encoded ``role-event-v1`` lines, oldest first. It is bounded in
events and bytes; the oldest entries are dropped first, and ``seq`` keeps rising across
drops, so a reader that sees the first ``seq`` above 1 knows earlier events were dropped.
No I/O here: the file store lives in an outbound adapter.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass

from cheeseless.domain.role_events import MAX_LINE_BYTES, SCHEMA

MAX_EVENTS = 2000
MAX_BYTES = 4 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class Entry:
    seq: int
    line: str


def _size(entry: Entry) -> int:
    return len(entry.line.encode("utf-8")) + 1


def trim(
    entries: Sequence[Entry], *, max_events: int = MAX_EVENTS, max_bytes: int = MAX_BYTES
) -> list[Entry]:
    """Drop the oldest entries until both bounds hold; the newest entry is always kept."""
    kept = list(entries[-max_events:]) if max_events > 0 else []
    total = sum(_size(e) for e in kept)
    while len(kept) > 1 and total > max_bytes:
        total -= _size(kept.pop(0))
    return kept


def render(entries: Sequence[Entry]) -> str:
    return "".join(e.line + "\n" for e in entries)


def parse_entries(text: str) -> list[Entry]:
    """Read a stored log, skipping anything that is not a valid, increasing role event."""
    entries: list[Entry] = []
    last = 0
    for line in text.splitlines():
        seq = _seq_of(line)
        if seq is None or seq <= last:
            continue
        entries.append(Entry(seq, line))
        last = seq
    return entries


def _seq_of(line: str) -> int | None:
    if not line or len(line.encode("utf-8", "replace")) > MAX_LINE_BYTES:
        return None
    try:
        doc = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        return None
    seq = doc.get("seq")
    if isinstance(seq, bool) or not isinstance(seq, int) or seq < 1:
        return None
    return seq


def tail(entries: Sequence[Entry], limit: int) -> list[Entry]:
    return list(entries[-limit:]) if limit > 0 else []


def after(entries: Sequence[Entry], seq: int) -> list[Entry]:
    return [e for e in entries if e.seq > seq]


def next_seq(entries: Sequence[Entry]) -> int:
    return entries[-1].seq + 1 if entries else 1
