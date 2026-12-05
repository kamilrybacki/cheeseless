"""The request-wide cap on newly tolerated relay k-grams (ADR 0029).

Each relay block keeps its own budget (ADR 0026, ADR 0027). On top of it, one request
may add at most ``NEW_TOLERATED_KGRAM_THRESHOLD`` distinct tolerated hashes to those
tolerated by earlier admitted requests. All fingerprints here are SYNTHETIC.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable

from mitmproxy.test import tflow

from cheeseless.adapters.outbound.egress.addon import EgressAddon
from cheeseless.app.egress_supervisor import EgressBlock
from cheeseless.domain.dlp import KGRAM_SIZE, DlpScanner, build_fingerprints
from cheeseless.domain.egress_policy import EgressPolicy
from cheeseless.domain.request_scan import (
    NEW_TOLERATED_KGRAM_THRESHOLD,
    TOOL_RESULT_KGRAM_THRESHOLD,
)

HOST = "api.example.test"
# Windows per chunk: under the per-block threshold, so every chunk alone only warns.
PER_CHUNK = TOOL_RESULT_KGRAM_THRESHOLD - 23
CHUNK = KGRAM_SIZE + PER_CHUNK - 1
CHUNKS = 12
HIDDEN_SIZE = CHUNK * CHUNKS
HIDDEN = hashlib.shake_256(b"relay-cap").hexdigest(HIDDEN_SIZE)[:HIDDEN_SIZE].encode()
# Over the request cap when sent together, under it one at a time.
SPLIT = NEW_TOLERATED_KGRAM_THRESHOLD // PER_CHUNK + 1
assert PER_CHUNK * SPLIT >= NEW_TOLERATED_KGRAM_THRESHOLD
assert SPLIT < CHUNKS


def _chunk(index: int) -> str:
    return HIDDEN[index * CHUNK : (index + 1) * CHUNK].decode()


class Calls:
    def __init__(self) -> None:
        self.hits: list[tuple] = []
        self.warnings: list[tuple] = []
        self.relayed: list[frozenset[int]] = []

    def addon(
        self,
        relayed: frozenset[int] = frozenset(),
        on_relayed: Callable[[frozenset[int]], None] | None = None,
        *,
        audit_fails: bool = False,
    ) -> EgressAddon:
        scanner = DlpScanner(build_fingerprints("a" * 64, [("acceptance/hidden/t.py", HIDDEN)], []))

        def on_audit(event: object) -> None:
            if audit_fails:
                raise OSError("audit store gone")

        return EgressAddon(
            EgressPolicy(frozenset({HOST})),
            scanner,
            on_hit=lambda *args: self.hits.append(args),
            on_warning=lambda *args: self.warnings.append(args),
            on_audit=on_audit,
            relayed=relayed,
            on_relayed=on_relayed or self.relayed.append,
        )


def _tool_results(indexes: list[int]) -> bytes:
    """One user message per chunk, each a tool_result with a little code around it."""
    messages = [
        {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": f"t{index}",
                    "content": [{"type": "text", "text": f"x = 1\n{_chunk(index)}\n"}],
                }
            ],
        }
        for index in indexes
    ]
    return json.dumps({"messages": messages}).encode()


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


def test_one_request_splitting_a_hidden_file_across_relay_blocks_is_blocked() -> None:
    calls = Calls()
    assert not _send(calls.addon(), _tool_results(list(range(SPLIT))))
    assert len(calls.hits) == 1
    _host, rule, _fingerprint, direction, location = calls.hits[0]
    assert (rule, direction) == ("kgram", "request")
    assert location == f"relay kgrams={PER_CHUNK * SPLIT}"
    assert calls.relayed == []


def test_a_long_session_re_sending_its_history_is_never_blocked() -> None:
    calls = Calls()
    addon = calls.addon()
    for turn in range(CHUNKS):
        assert _send(addon, _tool_results(list(range(turn + 1)))), turn
    assert calls.hits == []
    assert len(calls.relayed[-1]) == PER_CHUNK * CHUNKS


def test_the_remembered_hashes_carry_a_session_over_a_restart() -> None:
    first = Calls()
    addon = first.addon()
    for turn in range(CHUNKS):
        assert _send(addon, _tool_results(list(range(turn + 1))))
    resumed = Calls()
    assert _send(resumed.addon(first.relayed[-1]), _tool_results(list(range(CHUNKS))))
    assert resumed.hits == []


def test_without_the_remembered_hashes_a_long_history_counts_as_new() -> None:
    calls = Calls()
    assert not _send(calls.addon(), _tool_results(list(range(CHUNKS))))


def test_a_blocked_request_teaches_nothing() -> None:
    calls = Calls()
    addon = calls.addon()
    assert not _send(addon, _tool_results(list(range(SPLIT))))
    assert _send(addon, _tool_results([0]))
    assert len(calls.relayed) == 1 and len(calls.relayed[0]) == PER_CHUNK
    assert not _send(addon, _tool_results(list(range(SPLIT + 1))))


def test_a_request_without_new_tolerated_hashes_saves_nothing() -> None:
    calls = Calls()
    addon = calls.addon()
    assert _send(addon, _tool_results([0]))
    assert _send(addon, _tool_results([0]))
    assert _send(addon, json.dumps({"messages": [{"role": "user", "content": "hi"}]}).encode())
    assert len(calls.relayed) == 1


def test_a_failing_save_does_not_block_the_request_and_keeps_the_memory() -> None:
    calls = Calls()

    def broken(hashes: frozenset[int]) -> None:
        raise OSError("disk full")

    addon = calls.addon(on_relayed=broken)
    for turn in range(CHUNKS):
        assert _send(addon, _tool_results(list(range(turn + 1)))), turn
    assert calls.hits == []


def test_a_request_failing_its_audit_teaches_nothing() -> None:
    calls = Calls()
    addon = calls.addon(audit_fails=True)
    assert not _send(addon, _tool_results([0]))
    assert calls.relayed == []


def test_the_aggregate_location_is_a_valid_egress_block_location() -> None:
    block = EgressBlock(HOST, "kgram", "0" * 16, "request", "relay kgrams=205")
    assert block.location == "relay kgrams=205"
