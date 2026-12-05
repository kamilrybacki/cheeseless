"""The bounded per-role event log: pure trimming, parsing and slicing (ADR 0031)."""

from __future__ import annotations

import json

from cheeseless.domain import role_log
from cheeseless.domain.role_log import Entry


def entry(seq: int, pad: int = 0) -> Entry:
    body = {"schema": "role-event-v1", "seq": seq, "kind": "status", "pad": "x" * pad}
    return Entry(seq, json.dumps(body, separators=(",", ":")))


def test_limits_match_the_adr() -> None:
    assert (role_log.MAX_EVENTS, role_log.MAX_BYTES) == (2000, 4 * 1024 * 1024)


def test_trim_keeps_everything_under_both_bounds() -> None:
    entries = [entry(i) for i in range(1, 6)]
    assert role_log.trim(entries) == entries


def test_trim_drops_the_oldest_beyond_the_event_cap() -> None:
    entries = [entry(i) for i in range(1, 11)]
    kept = role_log.trim(entries, max_events=3)
    assert [e.seq for e in kept] == [8, 9, 10]


def test_trim_drops_the_oldest_beyond_the_byte_cap() -> None:
    entries = [entry(i, pad=100) for i in range(1, 11)]
    one = len(entries[0].line.encode()) + 1
    kept = role_log.trim(entries, max_bytes=one * 4 + 1)
    assert [e.seq for e in kept] == [7, 8, 9, 10]


def test_trim_always_keeps_the_newest_entry() -> None:
    assert [e.seq for e in role_log.trim([entry(1, pad=500)], max_bytes=10)] == [1]
    assert role_log.trim([]) == []


def test_render_and_parse_round_trip() -> None:
    entries = [entry(i) for i in (3, 4, 9)]
    assert role_log.parse_entries(role_log.render(entries)) == entries
    assert role_log.render([]) == ""


def test_parse_skips_malformed_foreign_and_non_increasing_lines() -> None:
    good = entry(5)
    text = "\n".join(
        [
            "not json",
            "[1]",
            json.dumps({"schema": "other-v1", "seq": 1}),
            json.dumps({"schema": "role-event-v1", "seq": "7"}),
            json.dumps({"schema": "role-event-v1", "seq": True}),
            json.dumps({"schema": "role-event-v1", "seq": 0}),
            good.line,
            entry(4).line,  # not above the previous seq
            entry(6).line,
            "",
        ]
    )
    assert [e.seq for e in role_log.parse_entries(text)] == [5, 6]


def test_parse_refuses_a_line_over_the_wire_limit() -> None:
    big = entry(1, pad=13 * 1024)
    assert role_log.parse_entries(big.line + "\n") == []


def test_tail_after_and_next_seq() -> None:
    entries = [entry(i) for i in range(1, 8)]
    assert [e.seq for e in role_log.tail(entries, 3)] == [5, 6, 7]
    assert role_log.tail(entries, 0) == []
    assert [e.seq for e in role_log.tail(entries, 99)] == list(range(1, 8))
    assert [e.seq for e in role_log.after(entries, 5)] == [6, 7]
    assert role_log.after(entries, 7) == []
    assert role_log.next_seq(entries) == 8
    assert role_log.next_seq([]) == 1
