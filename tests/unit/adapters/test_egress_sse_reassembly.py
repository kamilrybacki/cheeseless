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
