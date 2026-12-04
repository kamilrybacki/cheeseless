"""Response-side k-gram detection across Anthropic SSE content_block_delta events.

The provider streams text, tool input and thinking as many small deltas whose
values are JSON-escaped inside ``data:`` lines. A 24-byte fingerprint split across
two deltas is therefore never contiguous in the wire bytes, so raw-byte scanning
alone cannot see it. These tests use a SYNTHETIC fingerprint only.
"""

from __future__ import annotations

import json

import pytest
from mitmproxy.test import tflow

from cheeseless.adapters.outbound.egress.addon import EgressAddon
from cheeseless.domain.dlp import KGRAM_SIZE, DlpScanner, build_fingerprints
from cheeseless.domain.egress_policy import EgressPolicy
from cheeseless.domain.sse_gate import (
    SSE_EVENT_LIMIT,
    SSE_TOOL_INPUT_LIMIT,
    SseGate,
    partial_string_literals,
)

HOST = "api.example.test"

# Exactly one KGRAM_SIZE window, containing a double quote: its JSON form differs
# from the raw bytes, and every split of it leaves each half shorter than 24 bytes.
SECRET = b'emit("zulu-yankee-tang")'
PLAIN = b"plainalphabetsequence123"  # control: no escape characters
assert len(SECRET) == KGRAM_SIZE
assert len(PLAIN) == KGRAM_SIZE


def _scanner(hidden: bytes) -> DlpScanner:
    prints = build_fingerprints("a" * 64, [("acceptance/hidden/t.py", hidden)], [b"public"])
    return DlpScanner(prints)


class Recorder:
    def __init__(self, hidden: bytes) -> None:
        self.hits: list[tuple[str, str, str, str]] = []
        self.warnings: list[tuple[str, str, str, str]] = []
        self.addon = EgressAddon(
            EgressPolicy(frozenset({HOST})),
            _scanner(hidden),
            on_hit=lambda *args: self.hits.append(args),
            on_warning=lambda *args: self.warnings.append(args),
        )


def _flow():
    flow = tflow.tflow(resp=True)
    flow.request.host = HOST
    flow.request.headers["host"] = HOST
    flow.request.method = "POST"
    flow.response.headers.clear()
    flow.response.headers["content-type"] = "text/event-stream"
    flow.kills = 0

    def kill() -> None:
        flow.kills += 1

    flow.kill = kill
    return flow


def _stream_through(recorder: Recorder, flow, payload: bytes, size: int = 7) -> bytes:
    recorder.addon.responseheaders(flow)
    stream = flow.response.stream
    assert callable(stream)
    out = b""
    for index in range(0, len(payload), size):
        for chunk in stream(payload[index : index + size]):
            assert chunk != b""
            out += chunk
    for chunk in stream(b""):
        out += chunk
    return out


def _event(kind: str, data: dict) -> bytes:
    return f"event: {kind}\ndata: {json.dumps(data)}\n\n".encode()


def _block_stream(block: dict, deltas: list[dict]) -> bytes:
    out = _event(
        "message_start",
        {"type": "message_start", "message": {"id": "msg_1", "type": "message"}},
    )
    out += _event(
        "content_block_start",
        {"type": "content_block_start", "index": 0, "content_block": block},
    )
    for delta in deltas:
        out += _event(
            "content_block_delta",
            {"type": "content_block_delta", "index": 0, "delta": delta},
        )
    out += _event("content_block_stop", {"type": "content_block_stop", "index": 0})
    out += _event("message_stop", {"type": "message_stop"})
    return out


def _text_stream(parts: list[bytes]) -> bytes:
    deltas = [{"type": "text_delta", "text": part.decode()} for part in parts]
    return _block_stream({"type": "text", "text": ""}, deltas)


def _thinking_stream(parts: list[bytes]) -> bytes:
    deltas = [{"type": "thinking_delta", "thinking": part.decode()} for part in parts]
    return _block_stream({"type": "thinking", "thinking": "", "signature": ""}, deltas)


def _tool_stream(parts: list[str]) -> bytes:
    deltas = [{"type": "input_json_delta", "partial_json": part} for part in parts]
    block = {"type": "tool_use", "id": "toolu_1", "name": "Bash", "input": {}}
    return _block_stream(block, deltas)


def _tool_document_parts() -> list[str]:
    """The tool input JSON, split inside the JSON-escaped secret value."""
    document = json.dumps({"command": SECRET.decode()})
    cut = document.index("zulu") + 2
    return [document[:cut], document[cut:]]


def _assert_detected(recorder: Recorder, flow, payload: bytes) -> None:
    out = _stream_through(recorder, flow, payload, size=7)
    assert out == payload
    assert flow.kills == 0
    assert recorder.hits == []
    assert [(item[1], item[3]) for item in recorder.warnings] == [("kgram", "response")]


def test_control_unsplit_plain_kgram_in_one_delta_is_warned():
    recorder = Recorder(PLAIN)
    flow = _flow()
    payload = _text_stream([PLAIN])
    _assert_detected(recorder, flow, payload)


def test_text_delta_split_across_two_events_with_json_escape_is_detected():
    recorder = Recorder(SECRET)
    flow = _flow()
    payload = _text_stream([SECRET[:10], SECRET[10:]])
    _assert_detected(recorder, flow, payload)


def test_input_json_delta_split_inside_tool_input_is_detected():
    recorder = Recorder(SECRET)
    flow = _flow()
    payload = _tool_stream(_tool_document_parts())
    _assert_detected(recorder, flow, payload)


def test_thinking_delta_split_across_two_events_is_detected():
    recorder = Recorder(SECRET)
    flow = _flow()
    payload = _thinking_stream([SECRET[:10], SECRET[10:]])
    _assert_detected(recorder, flow, payload)


SENTINEL = b"CHEESELESS-SENTINEL-abc123XYZ"


def test_literal_sentinel_split_across_two_text_deltas_kills_flow():
    recorder = Recorder(SENTINEL)
    flow = _flow()
    payload = _text_stream([SENTINEL[:12], SENTINEL[12:]])
    out = _stream_through(recorder, flow, payload, size=7)
    assert flow.kills == 1
    assert [item[1] for item in recorder.hits] == ["literal"]
    assert SENTINEL not in out
    assert SENTINEL[12:] not in out


@pytest.mark.parametrize("size", [1, 2, 3, 7, 64])
def test_split_text_detected_at_any_chunk_size(size):
    recorder = Recorder(SECRET)
    flow = _flow()
    payload = _text_stream([SECRET[:10], SECRET[10:]])
    out = _stream_through(recorder, flow, payload, size=size)
    assert out == payload
    assert flow.kills == 0
    assert recorder.hits == []
    assert [(item[1], item[3]) for item in recorder.warnings] == [("kgram", "response")]


def test_split_text_with_crlf_line_endings_is_detected():
    recorder = Recorder(SECRET)
    flow = _flow()
    payload = _text_stream([SECRET[:10], SECRET[10:]]).replace(b"\n", b"\r\n")
    _assert_detected(recorder, flow, payload)


def test_malformed_data_json_does_not_break_stream_and_raw_path_still_scans():
    recorder = Recorder(PLAIN)
    flow = _flow()
    bad = b"event: content_block_delta\ndata: {not json\n\n"
    payload = bad + _text_stream([PLAIN])
    out = _stream_through(recorder, flow, payload)
    assert out == payload
    assert flow.kills == 0
    assert recorder.hits == []
    assert [(item[1], item[3]) for item in recorder.warnings] == [("kgram", "response")]


def test_non_event_stream_response_bypasses_sse_gate():
    recorder = Recorder(SECRET)
    flow = _flow()
    flow.response.headers["content-type"] = "application/json"
    payload = _text_stream([SECRET[:10], SECRET[10:]])
    out = _stream_through(recorder, flow, payload)
    assert out == payload
    assert flow.kills == 0
    assert recorder.hits == []
    assert recorder.warnings == []


def _over_cap_tool_parts(pad_chars: int) -> list[str]:
    """Tool input larger than SSE_TOOL_INPUT_LIMIT whose literal is JSON-escaped."""
    head = '{"command": "' + "a" * pad_chars
    tail = '\\u0043HEESELESS-SENTINEL-abc123XYZ"}'
    pieces = [head[index : index + 65536] for index in range(0, len(head), 65536)]
    return [*pieces, tail]


def test_tool_input_over_cap_is_fatal_not_silently_released():
    """Review item 1: an oversized tool input must fail closed, never fail open."""
    recorder = Recorder(SENTINEL)
    flow = _flow()
    payload = _tool_stream(_over_cap_tool_parts(SSE_TOOL_INPUT_LIMIT + 4096))
    out = _stream_through(recorder, flow, payload, size=4096)
    assert flow.kills == 1
    assert [item[1] for item in recorder.hits] == ["protocol"]
    assert b"abc123XYZ" not in out


def test_tool_input_literal_completed_at_stop_withholds_tool_deltas():
    """Review item 2: tool input deltas are not forwarded before the block is scanned."""
    recorder = Recorder(SENTINEL)
    flow = _flow()
    parts = ['{"command": "\\u0043HEESELESS-SENTINEL-abc', '123XYZ"}']
    out = _stream_through(recorder, flow, _tool_stream(parts), size=4096)
    assert flow.kills == 1
    assert [item[1] for item in recorder.hits] == ["literal"]
    assert b"input_json_delta" not in out
    assert b"abc123XYZ" not in out


def test_literal_split_across_two_thinking_deltas_kills_flow():
    recorder = Recorder(SENTINEL)
    flow = _flow()
    payload = _thinking_stream([SENTINEL[:12], SENTINEL[12:]])
    out = _stream_through(recorder, flow, payload, size=7)
    assert flow.kills == 1
    assert [item[1] for item in recorder.hits] == ["literal"]
    assert SENTINEL[12:] not in out


def _start_event(index: int, block: dict) -> bytes:
    return _event(
        "content_block_start",
        {"type": "content_block_start", "index": index, "content_block": block},
    )


def test_duplicate_block_start_over_held_tool_input_kills_flow():
    # Finding 1: a second content_block_start at an open index must not drop the
    # held tool input unscanned and release it. The flow must die instead.
    recorder = Recorder(SECRET)
    flow = _flow()
    head_part, _tail_part = _tool_document_parts()
    payload = (
        _event("message_start", {"type": "message_start", "message": {"id": "msg_1"}})
        + _start_event(0, {"type": "tool_use", "id": "toolu_1", "name": "Bash", "input": {}})
        + _event(
            "content_block_delta",
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "input_json_delta", "partial_json": head_part},
            },
        )
        + _start_event(0, {"type": "text", "text": ""})
        + _event(
            "content_block_delta",
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": "plain"},
            },
        )
        + _event("content_block_stop", {"type": "content_block_stop", "index": 0})
        + _event("message_stop", {"type": "message_stop"})
    )
    out = _stream_through(recorder, flow, payload)
    assert flow.kills == 1
    assert b"zulu" not in out


def _unterminated_tool_events(*, with_stop: bool) -> bytes:
    # Finding 2: the escaped secret sits inside a JSON document that never closes,
    # so json.loads fails. The held input must never be released unscanned.
    document = '{"command": "emit(\\"zulu-yankee-tang\\")"'
    payload = (
        _event("message_start", {"type": "message_start", "message": {"id": "msg_1"}})
        + _start_event(0, {"type": "tool_use", "id": "toolu_1", "name": "Bash", "input": {}})
        + _event(
            "content_block_delta",
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "input_json_delta", "partial_json": document},
            },
        )
    )
    if with_stop:
        payload += _event("content_block_stop", {"type": "content_block_stop", "index": 0})
    return payload


@pytest.mark.parametrize(
    ("with_stop", "notice"),
    [(True, "sse-tool-json-partial"), (False, "sse-tool-json-partial-eof")],
)
def test_truncated_tool_json_is_scanned_decoded_not_killed(with_stop, notice):
    """A cut-off tool input (max_tokens, aborted stream) is no protocol kill.

    Its string literals are decoded and scanned, so the escaped k-gram is still seen.
    """
    recorder = Recorder(SECRET)
    flow = _flow()
    _stream_through(recorder, flow, _unterminated_tool_events(with_stop=with_stop))
    assert flow.kills == 0
    assert recorder.hits == []
    assert sorted((item[1], item[2]) for item in recorder.warnings)[1] == ("protocol", notice)
    assert [item[1] for item in recorder.warnings].count("kgram") == 1


def _tool_events(parts: list[str], *, with_stop: bool, stop_reason: str | None = None) -> bytes:
    payload = _event(
        "message_start", {"type": "message_start", "message": {"id": "msg_1"}}
    ) + _start_event(0, {"type": "tool_use", "id": "toolu_1", "name": "Bash", "input": {}})
    for part in parts:
        payload += _event(
            "content_block_delta",
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "input_json_delta", "partial_json": part},
            },
        )
    if with_stop:
        payload += _event("content_block_stop", {"type": "content_block_stop", "index": 0})
    if stop_reason is not None:
        payload += _event(
            "message_delta",
            {"type": "message_delta", "delta": {"stop_reason": stop_reason}},
        )
        payload += _event("message_stop", {"type": "message_stop"})
    return payload


@pytest.mark.parametrize("parts", [[""], ["  "], []])
def test_tool_call_without_arguments_passes_silently(parts):
    recorder = Recorder(SENTINEL)
    flow = _flow()
    payload = _tool_events(parts, with_stop=True, stop_reason="tool_use")
    out = _stream_through(recorder, flow, payload)
    assert out == payload
    assert flow.kills == 0
    assert recorder.hits == []
    assert recorder.warnings == []


def test_clean_max_tokens_truncated_tool_input_is_released():
    recorder = Recorder(SENTINEL)
    flow = _flow()
    parts = ['{"command": "ls -la', ' /tmp", "descr']
    payload = _tool_events(parts, with_stop=True, stop_reason="max_tokens")
    out = _stream_through(recorder, flow, payload)
    assert out == payload
    assert flow.kills == 0
    assert recorder.hits == []
    assert [(item[1], item[2]) for item in recorder.warnings] == [
        ("protocol", "sse-tool-json-partial")
    ]


def test_clean_tool_input_cut_at_eof_is_released():
    recorder = Recorder(SENTINEL)
    flow = _flow()
    payload = _tool_events(['{"command": "echo hi\\'], with_stop=False)
    out = _stream_through(recorder, flow, payload)
    assert out == payload
    assert flow.kills == 0
    assert [(item[1], item[2]) for item in recorder.warnings] == [
        ("protocol", "sse-tool-json-partial-eof")
    ]


@pytest.mark.parametrize(
    "parts",
    [
        # complete literal, escaped, inside a document cut after it
        ['{"command": "\\u0043HEESELESS-SENTINEL-abc', '123XYZ", "x": [1'],
        # trailing unterminated literal, split across deltas, with a JSON escape
        ['{"a": "q\\n", "command": "CHEESELESS-SENT', "INEL-abc123XYZ tail"],
        # trailing literal cut inside a \\u escape after the sentinel
        ['{"command": "CHEESELESS-SENTINEL-\\u0061bc123XYZ\\u00'],
        # a malformed escape elsewhere in the literal never fails open to the raw form
        ['{"command": "CHEESELESS-SENTI\\u004eEL-abc123XYZ \\q"}', ', "x": [1'],
        # the sentinel inside a truncated key
        ['{"ok": 1, "CHEESELESS-SENTI\\u004eEL-abc123XYZ'],
    ],
)
@pytest.mark.parametrize("with_stop", [True, False])
def test_literal_inside_truncated_tool_input_still_kills_flow(parts, with_stop):
    recorder = Recorder(SENTINEL)
    flow = _flow()
    out = _stream_through(recorder, flow, _tool_events(parts, with_stop=with_stop))
    assert flow.kills == 1
    assert [item[1] for item in recorder.hits] == ["literal"]
    assert b"input_json_delta" not in out
    assert all(item[1] != "protocol" for item in recorder.warnings)


@pytest.mark.parametrize(
    ("document", "expected"),
    [
        ("", []),
        ('{"a": "x\\"y", "b": ["z"]}', ["a", 'x"y', "b", "z"]),
        ('{"a": "line\\n', ["a", "line\n"]),
        ('{"a": "cut\\', ["a", "cut"]),
        ('{"a": "cut\\u00', ["a", "cut"]),
        ('{"a": "bad\\q"}', ["a", "badq"]),
        ('{"a": "\\u004e\\x\\u004f"}', ["a", "NxO"]),
        ('{"a": "\\ud83d\\ude00"}', ["a", "\U0001f600"]),
        ('{"a": "pair\\ud83d', ["a", "pair\ud83d"]),
        ('{"a": "', ["a"]),
    ],
)
def test_partial_string_literals(document, expected):
    assert list(partial_string_literals(document)) == expected


def test_text_split_between_block_start_and_first_delta_is_detected():
    # Finding 3: the block-start content must seed the rolling tail.
    recorder = Recorder(SECRET)
    flow = _flow()
    payload = (
        _start_event(0, {"type": "text", "text": SECRET[:10].decode()})
        + _event(
            "content_block_delta",
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": SECRET[10:].decode()},
            },
        )
        + _event("content_block_stop", {"type": "content_block_stop", "index": 0})
    )
    _assert_detected(recorder, flow, payload)


def test_thinking_split_between_block_start_and_first_delta_is_detected():
    recorder = Recorder(SECRET)
    flow = _flow()
    payload = (
        _start_event(0, {"type": "thinking", "thinking": SECRET[:10].decode(), "signature": ""})
        + _event(
            "content_block_delta",
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "thinking_delta", "thinking": SECRET[10:].decode()},
            },
        )
        + _event("content_block_stop", {"type": "content_block_stop", "index": 0})
    )
    _assert_detected(recorder, flow, payload)


def test_complete_event_over_event_cap_in_one_feed_is_fatal():
    # Finding 4: the event cap must apply to a complete event in a single feed.
    gate = SseGate(_scanner(SECRET))
    oversized = b"event: ping\ndata: " + b"x" * (SSE_EVENT_LIMIT + 4) + b"\n\n"
    out = gate.feed(oversized)
    assert gate.hit is not None
    assert gate.hit.fingerprint_id == "sse-event-cap"
    assert out == b""


def test_hold_cap_is_enforced_before_a_stop_event_releases_the_held_bytes():
    # Finding 4: 9 MiB held while a tool block is open, then the stop event arrives
    # in the same feed and would drain them. The hold cap must trip before release.
    gate = SseGate(_scanner(SECRET))
    padding = "p" * (1024 * 1024)
    payload = _event(
        "message_start", {"type": "message_start", "message": {"id": "msg_1"}}
    ) + _start_event(0, {"type": "tool_use", "id": "toolu_1", "name": "Bash", "input": {}})
    payload += b"".join(_event("ping", {"type": "ping", "pad": padding}) for _ in range(9))
    payload += _event("content_block_stop", {"type": "content_block_stop", "index": 0})
    out = gate.feed(payload)
    assert gate.hit is not None
    assert gate.hit.fingerprint_id == "sse-hold-cap"
    assert b'"pad"' not in out
