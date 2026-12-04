"""Echo exemption and hit locations through the egress addon (ADR 0007).

All fingerprints are SYNTHETIC. The agent echoing a provider-emitted fragment back in
a later request must be admitted; anything else, and any literal sentinel, must not.
"""

from __future__ import annotations

import json

from mitmproxy.test import tflow

from cheeseless.adapters.outbound.egress.addon import EgressAddon
from cheeseless.domain.dlp import KGRAM_SIZE, DlpScanner, build_fingerprints
from cheeseless.domain.egress_policy import EgressPolicy

HOST = "api.example.test"
SECRET = b'emit("zulu-yankee-tang")'
OTHER = b"other-hidden-window-0099"
SENTINEL = b"CHEESELESS-SENTINEL-abc123XYZ"
assert len(SECRET) == KGRAM_SIZE
assert len(OTHER) == KGRAM_SIZE


def _scanner(*hidden: bytes) -> DlpScanner:
    artifacts = [(f"acceptance/hidden/{index}.py", data) for index, data in enumerate(hidden)]
    return DlpScanner(build_fingerprints("a" * 64, artifacts, [b"public"]))


class Calls:
    def __init__(self) -> None:
        self.hits: list[tuple] = []
        self.warnings: list[tuple] = []
        self.echoes: list[frozenset[int]] = []

    def addon(self, scanner: DlpScanner, echo: frozenset[int] = frozenset()) -> EgressAddon:
        return EgressAddon(
            EgressPolicy(frozenset({HOST})),
            scanner,
            on_hit=lambda *args: self.hits.append(args),
            on_warning=lambda *args: self.warnings.append(args),
            echo=echo,
            on_echo=lambda hashes: self.echoes.append(hashes),
        )


def _request_flow(body: bytes):
    flow = tflow.tflow()
    flow.request.host = HOST
    flow.request.headers["host"] = HOST
    flow.request.method = "POST"
    flow.request.path = "/v1/messages"
    flow.request.headers["content-type"] = "application/json"
    flow.request.content = body
    return flow


def _messages(text: bytes, role: str = "user") -> bytes:
    body = {"messages": [{"role": role, "content": [{"type": "text", "text": text.decode()}]}]}
    return json.dumps(body).encode()


def _response_flow():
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


def _event(kind: str, data: dict) -> bytes:
    return f"event: {kind}\ndata: {json.dumps(data)}\n\n".encode()


def _text_stream(parts: list[bytes]) -> bytes:
    out = _event(
        "content_block_start",
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
    )
    for part in parts:
        delta = {"type": "text_delta", "text": part.decode()}
        out += _event(
            "content_block_delta", {"type": "content_block_delta", "index": 0, "delta": delta}
        )
    out += _event("content_block_stop", {"type": "content_block_stop", "index": 0})
    return out


def _stream_through(addon: EgressAddon, flow, payload: bytes) -> None:
    addon.responseheaders(flow)
    stream = flow.response.stream
    for index in range(0, len(payload), 7):
        for _chunk in stream(payload[index : index + 7]):
            pass
    for _chunk in stream(b""):
        pass


def _hash_of(scanner: DlpScanner, data: bytes) -> frozenset[int]:
    return scanner.kgram_hits(data)


def test_json_escaped_fragment_is_blocked_before_any_echo_is_learned():
    calls = Calls()
    flow = _request_flow(_messages(SECRET))
    calls.addon(_scanner(SECRET)).request(flow)
    assert flow.response is not None
    assert flow.response.status_code == 403
    assert [item[1] for item in calls.hits] == ["kgram"]
    assert calls.hits[0][4] == "message=0 role=user block=text"


def test_response_echo_is_learned_and_its_later_json_escaped_echo_is_admitted():
    scanner = _scanner(SECRET)
    calls = Calls()
    addon = calls.addon(scanner)
    _stream_through(addon, _response_flow(), _text_stream([SECRET[:10], SECRET[10:]]))
    assert calls.echoes == [_hash_of(scanner, SECRET)]
    assert calls.hits == []

    flow = _request_flow(_messages(SECRET))
    addon.request(flow)
    assert flow.response is None
    assert flow.metadata.get("cheeseless_admitted")
    assert calls.hits == []


def test_echo_loaded_at_start_admits_the_echo_after_a_restart():
    scanner = _scanner(SECRET)
    calls = Calls()
    addon = calls.addon(scanner, echo=_hash_of(scanner, SECRET))
    flow = _request_flow(_messages(SECRET))
    addon.request(flow)
    assert flow.response is None
    assert calls.hits == []


def test_a_non_echoed_hidden_window_in_the_same_request_is_still_blocked():
    scanner = _scanner(SECRET, OTHER)
    calls = Calls()
    addon = calls.addon(scanner, echo=_hash_of(scanner, SECRET))
    body = json.dumps(
        {
            "messages": [
                {
                    "role": "user",
                    "content": [{"type": "text", "text": SECRET.decode() + " " + OTHER.decode()}],
                }
            ]
        }
    ).encode()
    flow = _request_flow(body)
    addon.request(flow)
    assert flow.response is not None
    assert flow.response.status_code == 403
    assert [item[1] for item in calls.hits] == ["kgram"]


def test_literal_sentinel_is_blocked_even_when_all_its_kgrams_are_exempt():
    scanner = _scanner(SENTINEL)
    calls = Calls()
    addon = calls.addon(scanner, echo=_hash_of(scanner, SENTINEL))
    flow = _request_flow(_messages(SENTINEL))
    addon.request(flow)
    assert flow.response is not None
    assert flow.response.status_code == 403
    assert [item[1] for item in calls.hits] == ["literal"]


def test_a_literal_hit_in_a_response_never_teaches_an_echo():
    scanner = _scanner(SENTINEL)
    calls = Calls()
    flow = _response_flow()
    addon = calls.addon(scanner)
    _stream_through(addon, flow, _text_stream([SENTINEL[:12], SENTINEL[12:]]))
    assert flow.kills == 1
    assert calls.echoes == []


def test_non_event_stream_responses_do_not_teach_echoes():
    scanner = _scanner(SECRET)
    calls = Calls()
    flow = _response_flow()
    flow.response.headers["content-type"] = "application/json"
    addon = calls.addon(scanner)
    addon.responseheaders(flow)
    stream = flow.response.stream
    list(stream(_text_stream([SECRET[:10], SECRET[10:]])))
    list(stream(b""))
    assert calls.echoes == []


def test_hit_callbacks_carry_a_location_and_never_the_matched_bytes():
    scanner = _scanner(SECRET, OTHER)
    calls = Calls()
    addon = calls.addon(scanner)
    body = json.dumps(
        {"messages": [{"role": "user", "content": [{"type": "text", "text": OTHER.decode()}]}]}
    ).encode()
    addon.request(_request_flow(body))
    assert len(calls.hits) == 1
    recorded = repr(calls.hits) + repr(calls.echoes)
    assert OTHER.decode() not in recorded
    assert "zulu" not in recorded
    assert calls.hits[0][4] == "message=0 role=user block=text"


def test_response_warning_carries_the_block_type_location():
    scanner = _scanner(SECRET)
    calls = Calls()
    addon = calls.addon(scanner)
    _stream_through(addon, _response_flow(), _text_stream([SECRET[:10], SECRET[10:]]))
    assert [item[4] for item in calls.warnings] == ["block=text"]


def test_echoed_kgram_is_admitted_but_reported_as_a_direction_echo_warning():
    """Review item 3: an echo is never silent. It is admitted and logged/audited."""
    scanner = _scanner(SECRET)
    calls = Calls()
    addon = calls.addon(scanner, echo=_hash_of(scanner, SECRET))
    flow = _request_flow(_messages(SECRET))
    addon.request(flow)
    assert flow.response is None
    assert calls.hits == []
    assert [(item[1], item[3]) for item in calls.warnings] == [("kgram", "echo")]
    assert calls.warnings[0][2] == f"{next(iter(_hash_of(scanner, SECRET))):016x}"


def _tool_result(text: bytes) -> bytes:
    block = {
        "type": "tool_result",
        "tool_use_id": "t1",
        "content": [{"type": "text", "text": text.decode()}],
    }
    return json.dumps({"messages": [{"role": "user", "content": [block]}]}).encode()


def test_a_convergent_window_read_back_in_a_tool_result_is_admitted_with_a_warning() -> None:
    calls = Calls()
    addon = calls.addon(_scanner(SECRET))
    flow = _request_flow(_tool_result(b"def f():\n    " + SECRET + b"\n"))
    addon.request(flow)
    assert flow.response is None
    assert calls.hits == []
    request_warnings = [item for item in calls.warnings if item[3] == "request"]
    assert len(request_warnings) == 1
    assert request_warnings[0][1] == "kgram"
    assert request_warnings[0][4] == "message=0 role=user block=tool_result kgrams=1"
    assert not [item for item in calls.warnings if item[3] == "echo"]


def test_a_hidden_file_read_back_in_a_tool_result_is_blocked() -> None:
    leak = bytes(range(32, 127)) * 3
    calls = Calls()
    addon = calls.addon(_scanner(leak))
    flow = _request_flow(_tool_result(leak))
    addon.request(flow)
    assert flow.response is not None
    assert flow.response.status_code == 403
    assert [item[1] for item in calls.hits] == ["kgram"]


def test_the_raw_byte_pass_does_not_reblock_a_tolerated_window() -> None:
    calls = Calls()
    addon = calls.addon(_scanner(OTHER))
    body = _tool_result(b"x = 1 " + OTHER + b" y = 2")
    assert OTHER in body  # unescaped, so the raw-byte pass sees it too
    flow = _request_flow(body)
    addon.request(flow)
    assert flow.response is None
    assert calls.hits == []
    assert [item[3] for item in calls.warnings] == ["request"]


def test_a_tolerated_window_shadowed_by_a_duplicate_key_is_blocked() -> None:
    calls = Calls()
    addon = calls.addon(_scanner(OTHER))
    leaky = _tool_result(b"x = 1 " + OTHER)[1:-1]
    clean = _tool_result(b"x = 1")[1:-1]
    flow = _request_flow(b"{" + leaky + b", " + clean + b"}")
    addon.request(flow)
    assert flow.response is not None
    assert flow.response.status_code == 403
