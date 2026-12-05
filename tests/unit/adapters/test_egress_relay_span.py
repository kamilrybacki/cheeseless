"""The raw-byte pass exempts a tolerated k-gram only inside its relay bytes (ADR 0030).

A relay block may carry program output whose JSON-escaped bytes match a hidden source
(a real newline is the two bytes ``\\n`` on the wire). Those windows are counted under
the block's budget and tolerated. The same escaped bytes anywhere else in the request
are not relayed output, and the raw-byte pass must still block them, even though the
decoded pass cannot see them there. All fingerprints here are SYNTHETIC.
"""

from __future__ import annotations

import json

from mitmproxy.test import tflow

from cheeseless.adapters.outbound.egress.addon import EgressAddon
from cheeseless.domain.dlp import KGRAM_SIZE, DlpScanner, build_fingerprints, rolling_hashes
from cheeseless.domain.egress_policy import EgressPolicy
from cheeseless.domain.hit_location import RAW
from cheeseless.domain.request_scan import scan_request
from cheeseless.domain.system_reminder import CLOSE, OPEN

HOST = "api.example.test"
# Two lines, each shorter than a k-gram, so only the escaped (wire) form can match;
# the hidden source holds them as one escaped string literal.
OUTPUT = "alpha bravo charlie\ndelta echo foxtrot"
HIDDEN = b'want = "' + json.dumps(OUTPUT)[1:-1].encode() + b'"\n'
ESCAPED = json.dumps(OUTPUT)[1:-1].encode()


def _scanner() -> DlpScanner:
    return DlpScanner(build_fingerprints("a" * 64, [("acceptance/hidden/t.py", HIDDEN)], []))


class Calls:
    def __init__(self) -> None:
        self.hits: list[tuple] = []
        self.warnings: list[tuple] = []

    def addon(self) -> EgressAddon:
        return EgressAddon(
            EgressPolicy(frozenset({HOST})),
            _scanner(),
            on_hit=lambda *args: self.hits.append(args),
            on_warning=lambda *args: self.warnings.append(args),
            on_audit=lambda event: None,
        )


def _send(addon: EgressAddon, body: bytes) -> bool:
    flow = tflow.tflow()
    flow.request.host = HOST
    flow.request.headers["host"] = HOST
    flow.request.method = "POST"
    flow.request.path = "/v1/messages"
    flow.request.headers["content-type"] = "application/json"
    flow.request.content = body
    addon.request(flow)
    return flow.response is None


def _tool_result(text: str) -> dict[str, object]:
    return {
        "role": "user",
        "content": [{"type": "tool_result", "tool_use_id": "t1", "content": text}],
    }


def _body(*messages: dict[str, object], **top: object) -> bytes:
    return json.dumps({**top, "messages": list(messages)}).encode()


def test_the_fixture_matches_only_on_the_wire() -> None:
    scanner = _scanner()
    assert scanner.scan(OUTPUT.encode()) is None
    assert scanner.scan(ESCAPED) is not None


def test_output_in_a_tool_result_is_tolerated_and_its_range_recorded() -> None:
    body = _body(_tool_result(OUTPUT))
    result = scan_request(body, _scanner())
    assert result.hit is None
    assert result.tolerated
    assert len(result.ranges) == 1
    start, end = result.ranges[0]
    assert ESCAPED in body[start:end]


def test_output_in_a_tool_result_is_admitted() -> None:
    calls = Calls()
    assert _send(calls.addon(), _body(_tool_result(OUTPUT)))
    assert calls.hits == []
    assert calls.warnings


def test_the_same_escaped_bytes_outside_the_relay_block_are_blocked() -> None:
    calls = Calls()
    body = _body(_tool_result(OUTPUT), system=OUTPUT)
    assert not _send(calls.addon(), body)
    assert len(calls.hits) == 1
    _host, rule, _fingerprint, direction, location = calls.hits[0]
    assert (rule, direction, location) == ("kgram", "request", RAW)


def test_the_same_escaped_bytes_in_an_assistant_turn_are_blocked() -> None:
    calls = Calls()
    body = _body(_tool_result(OUTPUT), {"role": "assistant", "content": OUTPUT})
    assert not _send(calls.addon(), body)
    assert calls.hits[0][4] == RAW


def test_output_inside_a_system_reminder_is_tolerated_only_there() -> None:
    text = f"please go on {OPEN}{OUTPUT}{CLOSE}"
    message = {"role": "user", "content": [{"type": "text", "text": text}]}
    result = scan_request(_body(message), _scanner())
    assert result.hit is None and result.tolerated
    body = _body(message)
    tagged = (OPEN + json.dumps(OUTPUT)[1:-1] + CLOSE).encode()
    assert [body[start:end] for start, end in result.ranges] == [tagged]
    calls = Calls()
    assert _send(calls.addon(), body)
    assert not _send(Calls().addon(), _body(message, system=OUTPUT))


def test_a_relayed_hash_blocks_in_a_window_straddling_the_range_edge() -> None:
    scanner = _scanner()
    hashes = list(rolling_hashes(HIDDEN, KGRAM_SIZE))
    relayed = frozenset(hashes)
    inside = scanner.with_relay(frozenset(), relayed, ((0, len(HIDDEN)),))
    assert inside.scan(HIDDEN) is None
    assert inside.echoed
    short = scanner.with_relay(frozenset(), relayed, ((0, len(HIDDEN) - 1),))
    assert short.scan(HIDDEN) is not None
    late = scanner.with_relay(frozenset(), relayed, ((1, len(HIDDEN)),))
    assert late.scan(HIDDEN) is not None


def test_a_hash_not_relayed_blocks_even_inside_a_range() -> None:
    scanner = _scanner()
    view = scanner.with_relay(frozenset(), frozenset(), ((0, len(HIDDEN)),))
    assert view.scan(HIDDEN) is not None


def _reminder_block(raw_text: bytes, **extra: str) -> bytes:
    """A request whose one user text block carries ``raw_text`` as its raw string token."""
    members = b"".join(f', "{key}": {json.dumps(value)}'.encode() for key, value in extra.items())
    return b'{"messages": [{"role": "user", "content": [{"type": "text", "text": "' + (
        raw_text + b'"' + members + b"}]}]}"
    )


def test_a_canonical_copy_in_a_sibling_key_is_not_the_reminder() -> None:
    # The real reminder escapes its newline as \u000a, so its raw bytes never hold the
    # canonical escape; a canonical copy in another key of the same block must block.
    odd = ESCAPED.replace(b"\\n", b"\\u000a")
    text = b"go on " + OPEN.encode() + odd + CLOSE.encode()
    body = _reminder_block(text, note=OUTPUT)
    result = scan_request(body, _scanner())
    assert result.hit is None
    assert all(ESCAPED not in body[start:end] for start, end in result.ranges)
    assert not _send(Calls().addon(), body)


def test_a_non_canonical_reminder_alone_is_admitted() -> None:
    # Escapes only the leading "a", so the escaped newline still matches and is relayed.
    odd = ESCAPED.replace(b"a", b"\\u0061", 1)
    body = _reminder_block(b"go on " + OPEN.encode() + odd + CLOSE.encode())
    result = scan_request(body, _scanner())
    assert result.hit is None and result.tolerated
    assert [body[start:end] for start, end in result.ranges] == [
        OPEN.encode() + odd + CLOSE.encode()
    ]
    assert _send(Calls().addon(), body)


def test_ranges_are_absolute_across_several_messages_and_blocks() -> None:
    first = _tool_result("unrelated output")
    reminder = {"role": "user", "content": [{"type": "text", "text": f"x {OPEN}{OUTPUT}{CLOSE}"}]}
    body = _body(first, {"role": "assistant", "content": "ok"}, _tool_result(OUTPUT), reminder)
    result = scan_request(body, _scanner())
    assert result.hit is None
    assert sum(ESCAPED in body[start:end] for start, end in result.ranges) == 2
    assert _send(Calls().addon(), body)


def test_non_ascii_reminder_text_maps_to_its_utf8_bytes() -> None:
    text = f"żółw {OPEN}źdźbło {OUTPUT}{CLOSE}"
    message = {"role": "user", "content": [{"type": "text", "text": text}]}
    body = json.dumps({"messages": [message]}, ensure_ascii=False).encode()
    result = scan_request(body, _scanner())
    assert [body[start:end].decode() for start, end in result.ranges] == [
        json.dumps(f"{OPEN}źdźbło {OUTPUT}{CLOSE}", ensure_ascii=False)[1:-1]
    ]
    assert _send(Calls().addon(), body)
