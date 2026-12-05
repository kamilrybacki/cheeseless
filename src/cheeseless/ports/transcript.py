"""Port of a transcript source: the new records of one role's harness transcript."""

from __future__ import annotations

from typing import Protocol

# One poll yields complete records (text) in file order. An ``int`` stands for a record that
# exceeded the size cap and was skipped unread: it carries the skipped size in bytes only.
Record = str | int


class TranscriptSource(Protocol):
    @property
    def found(self) -> bool:
        """True once a transcript file has been seen."""
        ...

    def poll(self) -> list[Record]:
        """New complete records since the last poll; [] when there is nothing new."""
        ...
