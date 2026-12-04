"""Hit direction and the response-side k-gram warning (ADR 0007, Q49 amendment)."""

from __future__ import annotations

from mitmproxy.test import tflow

from cheeseless.adapters.outbound.egress.addon import EgressAddon
from cheeseless.domain.dlp import DlpScanner, build_fingerprints
from cheeseless.domain.egress_policy import EgressPolicy

HOST = "api.example.test"
SENTINEL = b"CHEESELESS-SENTINEL-ab12cd34ef"
HIDDEN = b"def test_secret():\n    assert answer == 42\n    assert sorted([3, 1, 2]) == [1, 2, 3]\n"
HIDDEN_WITH_SENTINEL = HIDDEN + b"# " + SENTINEL + b"\n"


def _scanner(hidden: bytes = HIDDEN) -> DlpScanner:
    prints = build_fingerprints("a" * 64, [("acceptance/hidden/t.py", hidden)], [b"public"])
    return DlpScanner(prints)


class Recorder:
    def __init__(self, hidden: bytes = HIDDEN) -> None:
        self.hits: list[tuple[str, str, str, str, str]] = []
        self.warnings: list[tuple[str, str, str, str, str]] = []
        self.addon = EgressAddon(
            EgressPolicy(frozenset({HOST})),
            _scanner(hidden),
            on_hit=lambda *args: self.hits.append(args),
            on_warning=lambda *args: self.warnings.append(args),
        )


def _flow(*, request_body: bytes = b"", response_body: bytes = b""):
    flow = tflow.tflow(resp=True)
    flow.request.host = HOST
    flow.request.headers["host"] = HOST
    flow.request.method = "POST"
    flow.request.content = request_body
    flow.response.headers.clear()
    flow.response.headers["content-type"] = "text/event-stream"
    flow.response.content = response_body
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


def test_response_kgram_warns_with_direction_and_passes_every_byte():
    recorder = Recorder()
    flow = _flow()
    payload = b"data: " + HIDDEN + b"\n\n" + b"data: tail text\n\n"
    out = _stream_through(recorder, flow, payload)
    assert out == payload
    assert flow.kills == 0
    assert recorder.hits == []
    assert len(recorder.warnings) == 1
    host, rule, fingerprint, direction, location = recorder.warnings[0]
    assert (host, rule, direction) == (HOST, "kgram", "response")
    assert location == "other"
    assert fingerprint
    assert HIDDEN not in repr(recorder.warnings).encode()


def test_response_kgram_warns_once_per_flow_and_fingerprint():
    recorder = Recorder()
    flow = _flow()
    payload = b"data: " + HIDDEN + HIDDEN + HIDDEN + b"\n\n"
    out = _stream_through(recorder, flow, payload, size=11)
    assert out == payload
    ids = [warning[2] for warning in recorder.warnings]
    assert len(ids) == len(set(ids))
    assert recorder.hits == []


def test_response_literal_hit_is_still_fatal_and_carries_direction():
    recorder = Recorder(HIDDEN_WITH_SENTINEL)
    flow = _flow()
    payload = b"data: " + SENTINEL + b"\n\n"
    out = _stream_through(recorder, flow, payload, size=5)
    assert SENTINEL not in out
    assert flow.kills >= 1
    assert [(hit[1], hit[3]) for hit in recorder.hits] == [("literal", "response")]


def test_request_kgram_is_still_fatal_and_carries_direction():
    recorder = Recorder()
    flow = _flow(request_body=b'{"prompt": "' + HIDDEN.replace(b"\n", b" ") + b'"}')
    flow.request.headers["x-leak"] = HIDDEN.decode().replace("\n", " ")
    recorder.addon.request(flow)
    assert recorder.warnings == []
    assert len(recorder.hits) == 1
    assert recorder.hits[0][3] == "request"
    assert recorder.hits[0][1] in ("kgram", "literal")
