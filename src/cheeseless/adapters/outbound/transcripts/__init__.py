"""Per-launcher transcript adapters, chosen by the launcher profile's ``transcript`` key."""

from __future__ import annotations

from cheeseless.adapters.outbound.transcripts import claude, codex
from cheeseless.adapters.outbound.transcripts.common import TranscriptFormat

FORMATS: dict[str, TranscriptFormat] = {
    claude.FORMAT.name: claude.FORMAT,
    codex.FORMAT.name: codex.FORMAT,
}


def format_for(name: str | None) -> TranscriptFormat | None:
    """The adapter for a profile's ``transcript`` value; None means no view for this launcher."""
    if name is None:
        return None
    try:
        return FORMATS[name]
    except KeyError:
        raise ValueError(f"unknown transcript format: {name!r}") from None
