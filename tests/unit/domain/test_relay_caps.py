"""Caps on the relay budget (ADR 0029). All fingerprints here are SYNTHETIC."""

from __future__ import annotations

import json

from cheeseless.domain.dlp import KGRAM_SIZE, DlpScanner, build_fingerprints
from cheeseless.domain.request_scan import (
    MAX_REMINDERS_PER_BLOCK,
    NEW_TOLERATED_KGRAM_THRESHOLD,
    novel_tolerated_hit,
    scan_request,
)

WINDOW = 'emit("zulu-yankee-tang")'
assert len(WINDOW) == KGRAM_SIZE


def _scanner() -> DlpScanner:
    hidden = [("acceptance/hidden/t.py", WINDOW.encode())]
    return DlpScanner(build_fingerprints("a" * 64, hidden, [b"public"]))


def _text(reminders: int) -> bytes:
    pieces = ["<system-reminder>x</system-reminder>"] * (reminders - 1)
    text = "go " + " ".join([*pieces, f"<system-reminder>{WINDOW}</system-reminder>"])
    return json.dumps({"messages": [{"role": "user", "content": text}]}).encode()


def test_up_to_the_reminder_cap_a_block_keeps_the_relay_budget() -> None:
    result = scan_request(_text(MAX_REMINDERS_PER_BLOCK), _scanner())
    assert result.hit is None
    assert len(result.tolerated) == 1


def test_over_the_reminder_cap_the_whole_block_is_strict() -> None:
    result = scan_request(_text(MAX_REMINDERS_PER_BLOCK + 1), _scanner())
    assert result.hit is not None and result.hit.rule == "kgram"
    assert result.hit.location == "message=0 role=user block=text"
    assert result.tolerated == frozenset()


def test_novel_tolerated_hit_counts_only_hashes_not_seen_before() -> None:
    seen = frozenset(range(NEW_TOLERATED_KGRAM_THRESHOLD))
    fresh = frozenset(range(1000, 1000 + NEW_TOLERATED_KGRAM_THRESHOLD - 1))
    assert novel_tolerated_hit(seen, frozenset()) is not None
    assert novel_tolerated_hit(seen, seen) is None
    assert novel_tolerated_hit(seen | fresh, seen) is None
    hit = novel_tolerated_hit(seen | fresh | {5000}, seen)
    assert hit is not None
    assert hit.location == f"relay kgrams={NEW_TOLERATED_KGRAM_THRESHOLD}"
    assert hit.fingerprint_id == f"{1000:016x}"
